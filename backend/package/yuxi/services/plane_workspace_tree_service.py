"""Plane 科研空间树：用线程的短期 MCP 凭证读取可见树并按版本缓存。"""

from __future__ import annotations

import hashlib
import json
from urllib.parse import urlsplit

from yuxi.repositories.conversation_repository import ConversationRepository
from yuxi.services.plane_auth_service import plane_config
from yuxi.services.plane_mcp_client import PlaneMcpError, PlaneUnifiedMcpClient, load_plane_mcp_token
from yuxi.services.run_queue_service import get_redis_client
from yuxi.utils.logging_config import logger

TREE_TOOL = "plane_get_workspace_tree"
TREE_SCOPES = ("mine", "mentoring", "group")
TREE_CACHE_TTL_SECONDS = 300
STALE_ERROR_CODES = {"workspace_tree_stale", "tree_version_stale", "version_mismatch"}


class PlaneWorkspaceTreeError(Exception):
    """树读取失败；status_code 直接映射 HTTP 状态。"""

    def __init__(self, status_code: int, code: str, message: str, details: dict | None = None):
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details or {}


def default_tree_scope(plane_meta: dict | None) -> str:
    """按 Plane 侧 actor 角色旗标推导默认树范围。"""
    actor = (plane_meta or {}).get("actor") or {}
    if actor.get("is_main_pi") or actor.get("is_research_admin"):
        return "group"
    if actor.get("is_mentor"):
        return "mentoring"
    return "mine"


def _issuer_key(plane_mcp: dict) -> str:
    """按 Plane MCP 地址的 origin 隔离缓存，避免多 issuer 同名 workspace 串数据。"""
    parts = urlsplit(str(plane_mcp.get("url") or ""))
    origin = f"{parts.scheme}://{parts.netloc}" if parts.scheme and parts.netloc else str(plane_mcp.get("url") or "")
    return hashlib.sha256(origin.encode()).hexdigest()[:16]


def _version_key(value) -> str:
    return "latest" if value is None else str(value)


def _cache_key(uid: str, workspace_slug: str, scope: str, tree_version, depth: int, issuer: str) -> str:
    return f"plane:tree:{uid}:{issuer}:{workspace_slug}:{scope}:{_version_key(tree_version)}:{depth}"


async def _load_cached(key: str) -> dict | None:
    redis = await get_redis_client()
    raw = await redis.get(key)
    if raw is None:
        return None
    try:
        payload = json.loads(raw)
    except (TypeError, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


async def _save_cached(key: str, payload: dict) -> None:
    redis = await get_redis_client()
    await redis.set(key, json.dumps(payload, ensure_ascii=False), ex=TREE_CACHE_TTL_SECONDS)


def _error_code(exc: PlaneMcpError) -> str:
    """读取 Plane 工具级错误的机器码。

    统一 MCP 的工具错误把码放在 ``error_code``（与 REST 信封同名字段）；
    兼容仍按 ``code`` / ``data.code`` / ``data.details.code`` 传码的调用方与夹具。
    """
    error = exc.error if isinstance(exc.error, dict) else {}
    data = error.get("data")
    data = data if isinstance(data, dict) else {}
    details = data.get("details")
    details = details if isinstance(details, dict) else {}
    return str(error.get("error_code") or error.get("code") or data.get("code") or details.get("code") or "")


def _is_stale_error(exc: PlaneMcpError) -> bool:
    if _error_code(exc) in STALE_ERROR_CODES:
        return True
    error = exc.error if isinstance(exc.error, dict) else {}
    message = str(error.get("message") or "")
    return "stale" in message.lower()


async def _call_tree_tool(
    plane_mcp: dict,
    token: str,
    *,
    workspace_slug: str,
    scope: str,
    tree_version: int | None,
    depth: int,
) -> dict:
    client = PlaneUnifiedMcpClient(url=str(plane_mcp.get("url") or ""), token=token)
    arguments = {"workspace_slug": workspace_slug, "scope": scope, "depth": depth}
    if tree_version is not None:
        arguments["tree_version"] = tree_version
    raw = await client.call_tool(TREE_TOOL, arguments)
    try:
        payload = json.loads(raw)
    except (TypeError, ValueError) as exc:
        raise PlaneWorkspaceTreeError(502, "plane_tree_invalid", "Plane 返回的树数据不是合法 JSON。") from exc
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, dict):
        raise PlaneWorkspaceTreeError(502, "plane_tree_invalid", "Plane 返回的树数据缺少 data。")
    return data


async def get_workspace_tree(
    db,
    *,
    thread_id: str,
    user,
    scope: str | None = None,
    tree_version: int | None = None,
    depth: int = 3,
    refresh: bool = False,
) -> dict:
    """读取当前线程可见的 Plane 科研空间树。"""
    conversation = await ConversationRepository(db).get_conversation_by_thread_id(thread_id)
    if conversation is None or conversation.status == "deleted" or conversation.uid != user.uid:
        raise PlaneWorkspaceTreeError(404, "plane_thread_not_found", "会话不存在。")
    if not getattr(plane_config, "plane_workspace_tree_enabled", False):
        raise PlaneWorkspaceTreeError(404, "plane_workspace_tree_disabled", "科研空间树未启用。")

    plane = dict((conversation.extra_metadata or {}).get("plane") or {})
    plane_meta = dict(plane.get("plane_meta") or {})
    plane_mcp = dict(plane.get("plane_mcp") or {})
    research_context = dict(plane.get("research_context") or {})
    if not plane_mcp:
        raise PlaneWorkspaceTreeError(409, "plane_context_missing", "当前会话未绑定 Plane 科研空间。")
    workspace_slug = str(
        ((research_context.get("target") or {}).get("workspace_slug"))
        or ((plane_meta.get("workspace") or {}).get("slug"))
        or ""
    ).strip()
    if not workspace_slug:
        raise PlaneWorkspaceTreeError(409, "plane_workspace_missing", "当前会话缺少 Plane 工作区。")

    scope = scope or default_tree_scope(plane_meta)
    if scope not in TREE_SCOPES:
        raise PlaneWorkspaceTreeError(422, "plane_tree_scope_invalid", "scope 必须是 mine、mentoring 或 group。")
    if depth < 1 or depth > 4:
        raise PlaneWorkspaceTreeError(422, "plane_tree_depth_invalid", "depth 必须在 1 到 4 之间。")
    if tree_version is not None and tree_version < 1:
        raise PlaneWorkspaceTreeError(422, "plane_tree_version_invalid", "tree_version 必须大于 0。")

    token = await load_plane_mcp_token(thread_id)
    if not token:
        raise PlaneWorkspaceTreeError(409, "plane_token_expired", "会话凭证已过期，请发送一条消息后重试。")
    if TREE_TOOL not in set(plane_mcp.get("allowed_tools") or []):
        raise PlaneWorkspaceTreeError(409, "plane_tool_unavailable", "当前会话未授权科研空间树工具。")

    issuer = _issuer_key(plane_mcp)
    cache_key = _cache_key(user.uid, workspace_slug, scope, tree_version, depth, issuer)
    if not refresh:
        cached = await _load_cached(cache_key)
        if cached is not None:
            return {**cached, "scope": scope, "stale": False}

    try:
        data = await _call_tree_tool(
            plane_mcp,
            token,
            workspace_slug=workspace_slug,
            scope=scope,
            tree_version=tree_version,
            depth=depth,
        )
        stale = False
    except PlaneMcpError as exc:
        if _error_code(exc) == "plane_token_invalid":
            raise PlaneWorkspaceTreeError(409, "plane_token_expired", "会话凭证已过期，请发送一条消息后重试。") from exc
        if tree_version is None or not _is_stale_error(exc):
            logger.warning(f"plane workspace tree failed: thread={thread_id} scope={scope} error={_error_code(exc)}")
            raise PlaneWorkspaceTreeError(502, "plane_mcp_error", f"Plane 科研空间树读取失败：{exc}") from exc
        try:
            data = await _call_tree_tool(
                plane_mcp,
                token,
                workspace_slug=workspace_slug,
                scope=scope,
                tree_version=None,
                depth=depth,
            )
            stale = True
        except PlaneMcpError as retry_exc:
            logger.warning(
                "plane workspace tree stale retry failed: thread=%s scope=%s error=%s",
                thread_id,
                scope,
                _error_code(retry_exc),
            )
            raise PlaneWorkspaceTreeError(
                502, "plane_mcp_error", f"Plane 科研空间树读取失败：{retry_exc}"
            ) from retry_exc

    result = {**data, "scope": scope, "stale": stale}
    latest_version = result.get("tree_version")
    await _save_cached(_cache_key(user.uid, workspace_slug, scope, latest_version, depth, issuer), data)
    await _save_cached(_cache_key(user.uid, workspace_slug, scope, None, depth, issuer), data)
    return result
