"""Agent Backend 的 Sandbox runtime 路径契约。"""

from __future__ import annotations

import json
import os
import re
from pathlib import PurePosixPath

from deepagents.backends.utils import sanitize_tool_call_id

from yuxi.workspace.paths import normalize_workdir_path

_DEFAULT_VIRTUAL_PATH_PREFIX = "/home/gem/user-data"
_TOOL_RESULT_UNSAFE_CHARS_RE = re.compile(r"[^A-Za-z0-9_.-]+")
_TOOL_RESULT_JSON_SNIFF_LIMIT = 1024 * 1024
# 工具名与调用 ID 各自截断，保证 `<工具名>--<调用ID>.<后缀>` 不超过常见 255 字节文件名上限。
_TOOL_RESULT_NAME_PART_LIMIT = 96


def _get_virtual_path_prefix() -> str:
    """读取并规范化 Sandbox 的 user-data 虚拟根路径。"""
    prefix = os.getenv("SANDBOX_VIRTUAL_PATH_PREFIX") or _DEFAULT_VIRTUAL_PATH_PREFIX
    prefix = prefix.strip() or _DEFAULT_VIRTUAL_PATH_PREFIX
    return prefix if prefix.startswith("/") else f"/{prefix}"


VIRTUAL_PATH_PREFIX = _get_virtual_path_prefix()

VIRTUAL_SKILLS_PATH = "/home/gem/skills"
VIRTUAL_PERSONAL_SKILLS_PATH = f"{VIRTUAL_PATH_PREFIX.rstrip('/')}/agents/skills"
LARGE_TOOL_RESULTS_DIR_NAME = "large_tool_results"
CONVERSATION_HISTORY_DIR_NAME = "conversation_history"


def runtime_workdir_path(workdir_path: str) -> str:
    """把持久化 Workdir 标识映射到 Sandbox runtime。"""
    return f"{VIRTUAL_PATH_PREFIX.rstrip('/')}/{normalize_workdir_path(workdir_path)}"


def workdir_runtime_paths(workdir_path: str) -> tuple[str, str]:
    """返回当前 Workdir runtime 的大结果与对话历史目录。"""
    normalized = PurePosixPath(str(workdir_path)).as_posix().rstrip("/")
    if not normalized.startswith(f"{VIRTUAL_PATH_PREFIX.rstrip('/')}/"):
        raise ValueError("workdir_path must be a Backend runtime path")
    outputs = f"{normalized}/outputs"
    return (
        f"{outputs}/{LARGE_TOOL_RESULTS_DIR_NAME}",
        f"{outputs}/{CONVERSATION_HISTORY_DIR_NAME}",
    )


def runtime_user_data_path(workspace_path: str) -> str:
    """把 UserWorkspace scope 映射到 Sandbox user-data runtime。"""
    raw = str(workspace_path or "").strip()
    pure = PurePosixPath(raw)
    if not pure.is_absolute() or ".." in pure.parts or "\\" in raw or "://" in raw:
        raise ValueError("invalid Workspace scope path")
    root = VIRTUAL_PATH_PREFIX.rstrip("/")
    return root if pure.as_posix() == "/" else f"{root}{pure.as_posix()}"


def workspace_scope_from_runtime_path(runtime_path: str) -> str:
    """把 Sandbox user-data runtime 路径还原为 UserWorkspace scope。"""
    normalized = PurePosixPath(str(runtime_path)).as_posix()
    root = VIRTUAL_PATH_PREFIX.rstrip("/")
    if normalized == root:
        return "/"
    if not normalized.startswith(f"{root}/"):
        raise ValueError("runtime path is outside user-data")
    return f"/{normalized[len(root) + 1 :]}"


def runtime_path_for_workdir_scope(workdir_path: str, path: str | None) -> str:
    """把 Workdir scope 映射到 Sandbox runtime 绝对路径。"""
    raw = str(path or "/").strip() or "/"
    pure = PurePosixPath(raw)
    if not pure.is_absolute() or ".." in pure.parts or "\\" in raw or "://" in raw:
        raise ValueError("invalid Workdir scope path")
    workspace_root = f"/{normalize_workdir_path(workdir_path)}"
    workspace_path = workspace_root if pure.as_posix() == "/" else f"{workspace_root}{pure.as_posix()}"
    return runtime_user_data_path(workspace_path)


def workdir_scope_from_runtime_path(workdir_path: str, runtime_path: str) -> str:
    """把当前 Workdir runtime 路径还原为持久化 Workdir scope。"""
    normalized = PurePosixPath(str(runtime_path)).as_posix()
    root = runtime_workdir_path(workdir_path).rstrip("/")
    if normalized == root:
        return "/"
    if not normalized.startswith(f"{root}/"):
        raise ValueError("runtime path is outside the Workdir")
    return f"/{normalized[len(root) + 1 :]}"


def is_runtime_path(path: str) -> bool:
    """判断绝对路径是否属于 Agent Backend 的 runtime 命名空间。"""
    normalized = PurePosixPath(str(path)).as_posix()
    roots = (VIRTUAL_PATH_PREFIX.rstrip("/"), VIRTUAL_SKILLS_PATH.rstrip("/"))
    return any(normalized == root or normalized.startswith(f"{root}/") for root in roots)


def tool_result_filename(tool_name: str | None, tool_call_id: str | None, content: str) -> str:
    """生成用户可读的工具结果落盘文件名：`<工具名>--<tool_call_id>.<json|txt>`。

    工具名中的路径字符折叠为 `-`，空名回退 `tool`；调用 ID 由上游规则去除分隔符，
    保证文件名仍能与消息中的 tool_call_id 对应。两段都截断到安全长度，避免超长工具名
    让底层写入失败。
    """
    safe_tool_name = (
        _TOOL_RESULT_UNSAFE_CHARS_RE.sub("-", str(tool_name or "").strip()).strip(".-")[:_TOOL_RESULT_NAME_PART_LIMIT]
        or "tool"
    )
    safe_call_id = (sanitize_tool_call_id(tool_call_id) if tool_call_id else "unknown")[:_TOOL_RESULT_NAME_PART_LIMIT]
    return f"{safe_tool_name}--{safe_call_id}.{_tool_result_extension(content)}"


def _tool_result_extension(content: str) -> str:
    """按内容判定后缀：可解析的 JSON 取 `.json`，其余取 `.txt`。"""
    if len(content) > _TOOL_RESULT_JSON_SNIFF_LIMIT or content.lstrip()[:1] not in {"[", "{"}:
        return "txt"
    try:
        json.loads(content)
    except (RecursionError, ValueError):
        return "txt"
    return "json"


__all__ = [
    "CONVERSATION_HISTORY_DIR_NAME",
    "LARGE_TOOL_RESULTS_DIR_NAME",
    "VIRTUAL_PATH_PREFIX",
    "VIRTUAL_PERSONAL_SKILLS_PATH",
    "VIRTUAL_SKILLS_PATH",
    "is_runtime_path",
    "runtime_path_for_workdir_scope",
    "runtime_user_data_path",
    "runtime_workdir_path",
    "tool_result_filename",
    "workdir_scope_from_runtime_path",
    "workspace_scope_from_runtime_path",
    "workdir_runtime_paths",
]
