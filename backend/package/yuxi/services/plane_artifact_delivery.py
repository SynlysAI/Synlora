"""Plane 课题 Workspace 交付：读取 present_artifacts 文件并经 Plane MCP 上传。

本模块只负责字节与 MCP 传输；事件投影与幂等状态由 ``plane_session_compat_service``
统一管理，保证事件流与交付状态一致。文件只经 ``Workspace`` no-follow 边界有界复制到
服务临时文件，Service 层不拼接 UserWorkspace 宿主路径。
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import json
import mimetypes
import os
import tempfile
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path, PurePosixPath
from typing import Any

import httpx

from yuxi.agents.backends.paths import runtime_path_for_workdir_scope, workspace_scope_from_runtime_path
from yuxi.services.plane_mcp_client import PlaneUnifiedMcpClient
from yuxi.workspace.errors import FileTransferLimitError
from yuxi.workspace.filesystem import Workspace

CHUNK_BYTES = 16 * 1024
HTTP_PUT_MIN_BYTES = 1024 * 1024
POLL_ATTEMPTS = 60
POLL_SECONDS = 2.0
# 与 Plane ``WORKSPACE_DELIVERY_ASSET_MAX_BYTES`` 默认值一致，超过即拒绝投递
ARTIFACT_MAX_BYTES = 5 * 1024 * 1024 * 1024


class ArtifactDeliveryError(RuntimeError):
    """Raised when one artifact cannot be delivered to Plane."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def kind_for(file_name: str) -> str:
    """Map a delivered file to the artifact kind used by the Plane card."""
    extension = PurePosixPath(str(file_name or "")).suffix.lower()
    if extension in {".md", ".markdown", ".html", ".htm", ".pdf", ".doc", ".docx", ".txt"}:
        return "report"
    if extension in {".csv", ".json", ".yaml", ".yml", ".xlsx", ".xls"}:
        return "data"
    if extension in {".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp"}:
        return "figure"
    return "other"


def stage_artifact(uid: str, workdir_path: str, source_path: str, target_path: str) -> int:
    """把 ``present_artifacts`` 登记的文件经 Workspace no-follow 边界有界复制到临时文件。

    Args:
        uid: Synlora user uid（Plane 会话为 ``plane:<user id>``）。
        workdir_path: Project workdir 在 UserWorkspace 内的相对路径。
        source_path: 传给 ``present_artifacts`` 的路径；相对路径按当前 workdir 解析。
        target_path: 接收字节的服务端临时文件。

    Returns:
        写入的字节数。

    Raises:
        ArtifactDeliveryError: 路径越出用户工作区、不是普通文件或超过大小上限。
    """
    raw = str(source_path or "").strip()
    if not raw:
        raise ArtifactDeliveryError("invalid_path", "交付文件路径为空。")
    try:
        if not raw.startswith("/"):
            raw = runtime_path_for_workdir_scope(str(workdir_path), f"/{raw.lstrip('/')}")
        scope = workspace_scope_from_runtime_path(raw)
    except ValueError as exc:
        raise ArtifactDeliveryError("invalid_path", "交付文件不在当前用户工作区内。") from exc
    try:
        return Workspace(uid).download_authorized_file_to_path(scope, target_path, ARTIFACT_MAX_BYTES)
    except FileTransferLimitError as exc:
        raise ArtifactDeliveryError("file_too_large", "交付文件超过大小限制。") from exc
    except (FileNotFoundError, NotADirectoryError) as exc:
        raise ArtifactDeliveryError("file_not_found", "交付文件不存在或不是普通文件。") from exc
    except (IsADirectoryError, PermissionError, ValueError) as exc:
        raise ArtifactDeliveryError("invalid_path", "交付文件不是可读取的普通文件。") from exc


@asynccontextmanager
async def staged_artifact(uid: str, workdir_path: str, source_path: str) -> AsyncIterator[tuple[Path, int]]:
    """Stage one artifact into a service temp file off the event loop and always remove it."""
    descriptor, temp_path = tempfile.mkstemp(prefix="yuxi-plane-delivery-")
    os.close(descriptor)
    try:
        size = await asyncio.to_thread(stage_artifact, uid, workdir_path, source_path, temp_path)
        yield Path(temp_path), size
    finally:
        await asyncio.to_thread(_unlink_quietly, temp_path)


def _unlink_quietly(path: str) -> None:
    """Remove the staging file; a concurrent cleanup is not an error."""
    with contextlib.suppress(FileNotFoundError):
        os.unlink(path)


def sha256_file(path: Path) -> str:
    """Hash one file in bounded chunks."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while block := handle.read(1024 * 1024):
            digest.update(block)
    return digest.hexdigest()


def parse_mcp_json(text: str) -> dict[str, Any]:
    """Parse the canonical JSON text returned by a Plane MCP tool."""
    try:
        value = json.loads(text)
    except ValueError as exc:
        raise ArtifactDeliveryError("invalid_mcp_response", "Plane MCP 返回了无法解析的结果。") from exc
    if isinstance(value, dict) and value.get("error_code"):
        raise ArtifactDeliveryError(str(value["error_code"]), str(value.get("message") or "Plane MCP 调用失败。"))
    if not isinstance(value, dict):
        raise ArtifactDeliveryError("invalid_mcp_response", "Plane MCP 返回了非对象结果。")
    return value


async def upload_via_http(session: dict[str, Any], path: Path) -> bool:
    """Try one bounded HTTP PUT; return ``False`` when the URL is unreachable."""
    http = session.get("http") or {}
    url = str(http.get("url") or "")
    if not url:
        return False
    headers = dict(http.get("headers") or {})
    try:
        async with httpx.AsyncClient(timeout=30.0, follow_redirects=False) as client:
            with path.open("rb") as handle:
                response = await client.put(url, content=handle, headers=headers)
        return response.status_code < 300
    except httpx.HTTPError:
        return False


async def upload_via_chunks(client: PlaneUnifiedMcpClient, session_id: str, path: Path, size: int) -> None:
    """Upload one file through the bounded Base64 MCP chunk channel."""
    offset = 0
    with path.open("rb") as handle:
        while offset < size:
            block = handle.read(min(CHUNK_BYTES, size - offset))
            if not block:
                raise ArtifactDeliveryError("size_mismatch", "交付文件在读取时被截断。")
            result = parse_mcp_json(
                await client.call_tool(
                    "plane_upload_file_chunk",
                    {
                        "session_id": session_id,
                        "offset": offset,
                        "content_base64": base64.b64encode(block).decode("ascii"),
                    },
                )
            )
            next_offset = int(result.get("next_offset") or offset + len(block))
            if next_offset != offset + len(block):
                raise ArtifactDeliveryError("invalid_offset", "Plane 要求的续传偏移与本地不一致。")
            offset = next_offset


async def poll_write_result(client: PlaneUnifiedMcpClient, workspace_slug: str, request_id: str) -> dict[str, Any]:
    """Poll the durable write result until Plane publishes the file or fails."""
    for _ in range(POLL_ATTEMPTS):
        result = parse_mcp_json(
            await client.call_tool(
                "plane_get_write_result",
                {"workspace_slug": workspace_slug, "request_id": request_id},
            )
        )
        if result.get("business_published"):
            return result
        phase = str(result.get("phase") or "")
        if phase == "FAILED" or result.get("error_code"):
            raise ArtifactDeliveryError(
                str(result.get("error_code") or "delivery_failed"),
                "Plane 未能完成文件登记，请稍后重试。",
            )
        await asyncio.sleep(POLL_SECONDS)
    raise ArtifactDeliveryError("delivery_timeout", "Plane 文件登记超时，请稍后重试。")


def content_type_for(file_name: str) -> str:
    """Return a stable content type for one delivered file."""
    return mimetypes.guess_type(str(file_name or ""))[0] or "application/octet-stream"


__all__ = [
    "ArtifactDeliveryError",
    "ARTIFACT_MAX_BYTES",
    "content_type_for",
    "kind_for",
    "parse_mcp_json",
    "poll_write_result",
    "sha256_file",
    "stage_artifact",
    "staged_artifact",
    "upload_via_chunks",
    "upload_via_http",
]
