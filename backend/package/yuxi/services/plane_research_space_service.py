"""Plane 科研空间常驻入口：按当前用户的 Plane 绑定读取可见树。

线程级树入口依赖会话 metadata 里的短期 MCP 凭证；本服务面向 /workspace 与
普通对话，使用 Synlora 服务端共享凭证调用 Plane 的只读服务端点，并由 Plane
按目标用户重新计算成员关系与 ACL。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime

import httpx
from yuxi.repositories.plane_account_link_repository import PlaneAccountLinkRepository
from yuxi.services.plane_auth_service import plane_config
from yuxi.services.plane_workspace_tree_service import PlaneWorkspaceTreeError
from yuxi.services.run_queue_service import get_redis_client
from yuxi.utils.logging_config import logger

TREE_SCOPES = ("mine", "mentoring", "group")
TREE_CACHE_TTL_SECONDS = 300
TREE_REQUEST_TIMEOUT_SECONDS = 10.0


@dataclass(frozen=True)
class PlaneResearchSpaceBinding:
    """当前用户在 Plane 侧的身份与工作区。"""

    plane_user_id: str
    workspace_id: str


async def resolve_research_space_binding(db, user) -> PlaneResearchSpaceBinding | None:
    """读取当前用户的 Plane 账户绑定；未绑定时返回 None。"""
    links = await PlaneAccountLinkRepository(db).list_for_synlora_user(user.id)
    candidates = [link for link in links if link.plane_user_id and link.plane_workspace_id]
    if not candidates:
        return None
    latest = max(candidates, key=lambda link: link.updated_at or link.created_at or datetime.min)
    return PlaneResearchSpaceBinding(
        plane_user_id=str(latest.plane_user_id),
        workspace_id=str(latest.plane_workspace_id),
    )


def _cache_key(uid: str, workspace_id: str, scope: str, tree_version, depth: int) -> str:
    version = "latest" if tree_version is None else str(tree_version)
    return f"plane:research-space:{uid}:{workspace_id}:{scope}:{version}:{depth}"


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


def _workspace_summary(data: dict, binding: PlaneResearchSpaceBinding) -> dict:
    nodes = data.get("nodes") if isinstance(data.get("nodes"), list) else []
    root = next((node for node in nodes if isinstance(node, dict) and node.get("type") == "WORKSPACE"), None)
    root = root or {}
    root_data = root.get("data") if isinstance(root.get("data"), dict) else {}
    plane_object = root.get("plane_object") if isinstance(root.get("plane_object"), dict) else {}
    return {
        "id": str(data.get("workspace_id") or plane_object.get("id") or binding.workspace_id),
        "slug": str(root_data.get("slug") or ""),
        "name": str(root.get("label") or ""),
    }


async def _call_plane(
    *,
    binding: PlaneResearchSpaceBinding,
    scope: str,
    tree_version: int | None,
    depth: int,
) -> tuple[dict | None, bool, int | None]:
    """返回 ``(tree_data, stale, latest_tree_version)``。"""
    base_url = (plane_config.plane_base_url or "").rstrip("/")
    url = f"{base_url}/api/research/workspaces/{binding.workspace_id}/synlora/workspace-tree/"
    params = {"scope": scope, "depth": depth}
    if tree_version is not None:
        params["tree_version"] = tree_version
    headers = {
        "Authorization": f"Bearer {plane_config.plane_service_token}",
        "X-Plane-User-ID": binding.plane_user_id,
    }
    try:
        async with httpx.AsyncClient(timeout=TREE_REQUEST_TIMEOUT_SECONDS, follow_redirects=False) as client:
            response = await client.get(url, params=params, headers=headers)
    except httpx.HTTPError as exc:
        raise PlaneWorkspaceTreeError(502, "plane_tree_unavailable", "Plane 科研空间服务暂不可用。") from exc

    if response.status_code == 401:
        raise PlaneWorkspaceTreeError(503, "plane_service_unauthorized", "Plane 服务凭证校验失败。")
    if response.status_code == 403:
        raise PlaneWorkspaceTreeError(403, "plane_permission_denied", "当前账号没有该科研空间的访问权限。")
    if response.status_code == 404:
        raise PlaneWorkspaceTreeError(404, "plane_workspace_missing", "Plane 科研空间不存在或不可访问。")
    if response.status_code == 409:
        try:
            payload = response.json()
        except ValueError:
            payload = {}
        # Plane 把最新版本放在 `details` 里（统一错误信封）；顶层写法仅作兼容。
        payload = payload if isinstance(payload, dict) else {}
        details = payload.get("details")
        latest = (details if isinstance(details, dict) else payload).get("latest_tree_version")
        return None, True, int(latest) if isinstance(latest, int) else None
    if response.status_code >= 400:
        logger.warning(
            "plane research space failed: workspace=%s scope=%s status=%s",
            binding.workspace_id,
            scope,
            response.status_code,
        )
        raise PlaneWorkspaceTreeError(502, "plane_tree_unavailable", "Plane 科研空间树读取失败。")
    try:
        payload = response.json()
    except ValueError as exc:
        raise PlaneWorkspaceTreeError(502, "plane_tree_invalid", "Plane 返回的树数据不是合法 JSON。") from exc
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, dict):
        raise PlaneWorkspaceTreeError(502, "plane_tree_invalid", "Plane 返回的树数据缺少 data。")
    return data, False, None


async def get_research_space_tree(
    db,
    *,
    user,
    scope: str | None = None,
    tree_version: int | None = None,
    depth: int = 3,
    refresh: bool = False,
) -> dict:
    """读取当前用户可见的 Plane 科研空间树。"""
    if not getattr(plane_config, "plane_workspace_tree_enabled", False):
        raise PlaneWorkspaceTreeError(404, "plane_workspace_tree_disabled", "科研空间树未启用。")
    binding = await resolve_research_space_binding(db, user)
    if binding is None:
        raise PlaneWorkspaceTreeError(
            404,
            "plane_binding_missing",
            "当前账号未绑定 Plane 科研空间。请在 Plane 个人设置中配置 Synlora 访问令牌后重新进入，或联系管理员。",
        )
    if not (plane_config.plane_base_url or "").strip() or not (plane_config.plane_service_token or "").strip():
        raise PlaneWorkspaceTreeError(503, "plane_not_configured", "Plane 科研空间服务未配置。")

    scope = scope or "mine"
    if scope not in TREE_SCOPES:
        raise PlaneWorkspaceTreeError(422, "plane_tree_scope_invalid", "scope 必须是 mine、mentoring 或 group。")
    if depth < 1 or depth > 4:
        raise PlaneWorkspaceTreeError(422, "plane_tree_depth_invalid", "depth 必须在 1 到 4 之间。")
    if tree_version is not None and tree_version < 1:
        raise PlaneWorkspaceTreeError(422, "plane_tree_version_invalid", "tree_version 必须大于 0。")

    cache_key = _cache_key(str(user.uid), binding.workspace_id, scope, tree_version, depth)
    if not refresh:
        cached = await _load_cached(cache_key)
        if cached is not None:
            return {
                **cached,
                "scope": scope,
                "stale": False,
                "workspace": _workspace_summary(cached, binding),
            }

    data, stale, latest_version = await _call_plane(
        binding=binding,
        scope=scope,
        tree_version=tree_version,
        depth=depth,
    )
    if stale:
        retry_version = latest_version
        data, retry_stale, _ = await _call_plane(
            binding=binding,
            scope=scope,
            tree_version=retry_version,
            depth=depth,
        )
        if retry_stale or data is None:
            raise PlaneWorkspaceTreeError(502, "plane_tree_unavailable", "Plane 科研空间树版本持续过期。")
    result = {**data, "scope": scope, "stale": stale, "workspace": _workspace_summary(data, binding)}
    version = result.get("tree_version")
    await _save_cached(_cache_key(str(user.uid), binding.workspace_id, scope, version, depth), data)
    await _save_cached(_cache_key(str(user.uid), binding.workspace_id, scope, None, depth), data)
    return result
