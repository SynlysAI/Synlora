"""Synlora → Plane 的 Bot 服务间调用：授权、绑定、结算与订阅同步。

所有调用都带服务令牌与 ``X-Plane-User-ID``，由 Plane 每次重算成员关系；
本模块不缓存任何授权结果，``authorize-ask`` 的短缓存只影响可见性延迟。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

import httpx
from sqlalchemy.ext.asyncio import AsyncSession
from yuxi.repositories.plane_account_link_repository import PlaneAccountLinkRepository
from yuxi.services.bot_cache import cache_get, cache_set
from yuxi.services.bot_config import (
    AUTHORIZE_ASK_CACHE_SECONDS,
    MAX_ASK_INSTANCE_IDS,
    MAX_SUBSCRIPTIONS,
    PLANE_BOT_TIMEOUT_SECONDS,
)
from yuxi.services.bot_errors import BotError
from yuxi.services.plane_auth_service import plane_config
from yuxi.storage.postgres.models_business import User
from yuxi.utils.logging_config import logger


def _base_url(workspace_id: str) -> str:
    """构造指定 Plane 工作区的 Bot 服务端点根地址。"""
    base = (plane_config.plane_base_url or "").rstrip("/")
    if not base:
        raise BotError("plane_unavailable", "Plane 集成未配置")
    return f"{base}/api/research/workspaces/{workspace_id}/synlora/bots"


def _workspace_url(workspace_id: str) -> str:
    """构造 Plane 工作区解析端点地址。"""
    base = (plane_config.plane_base_url or "").rstrip("/")
    if not base:
        raise BotError("plane_unavailable", "Plane 集成未配置")
    return f"{base}/api/research/workspaces/{workspace_id}/synlora/workspace/"


def _service_root_url() -> str:
    """构造 Plane 服务间 Bot 管理端点根地址。"""
    base = (plane_config.plane_base_url or "").rstrip("/")
    if not base:
        raise BotError("plane_unavailable", "Plane 集成未配置")
    return f"{base}/api/research/synlora/bots"


def _bot_scopes_url(workspace_id: str) -> str:
    """构造 Plane 组织范围端点地址。"""
    base = (plane_config.plane_base_url or "").rstrip("/")
    if not base:
        raise BotError("plane_unavailable", "Plane 集成未配置")
    return f"{base}/api/research/workspaces/{workspace_id}/synlora/bot-scopes/"


def _service_token() -> str:
    """读取 Plane 服务间调用凭据，未配置时按不可用处理。"""
    token = (plane_config.plane_service_token or "").strip()
    if not token:
        raise BotError("plane_unavailable", "Plane 服务凭证未配置")
    return token


def _command_error(response: httpx.Response) -> BotError:
    """把 Plane 命令错误映射回稳定的 BotError，保留冲突与权限语义。"""
    body = _json_body(response)
    code = str(body.get("code") or "")
    message = str(body.get("message") or body.get("reason") or "Plane 拒绝本次操作")
    if code in {
        "bot_forbidden",
        "bot_instance_not_found",
        "bot_workspace_not_found",
        "bot_invalid_request",
        "bot_request_conflict",
        "bot_binding_revision_conflict",
        "bot_binding_state_conflict",
        "bot_workspace_feature_disabled",
        "research_workspace_not_found",
    }:
        if code == "research_workspace_not_found":
            code = "bot_workspace_not_found"
        return BotError(code, message, status_code=response.status_code)
    if response.status_code == 403:
        return BotError("bot_forbidden", message, status_code=403)
    if response.status_code == 404:
        return BotError("bot_instance_not_found", message, status_code=404)
    if response.status_code == 409:
        return BotError("bot_binding_state_conflict", message, status_code=409)
    if response.status_code in (400, 422):
        return BotError("bot_invalid_request", message, status_code=response.status_code)
    return BotError("plane_unavailable", "Plane 工作区 Bot 服务不可用", status_code=503)


async def resolve_plane_user_id(db: AsyncSession, user: User, workspace_id: str) -> str:
    """读取该 Synlora 用户在指定 Plane 工作区的身份。

    Raises:
        BotError: 没有该工作区的绑定时按 ``not_member`` 拒绝。
    """
    links = await PlaneAccountLinkRepository(db).list_for_synlora_user(user.id)
    candidates = [
        link
        for link in links
        if link.plane_user_id and (not workspace_id or str(link.plane_workspace_id) == str(workspace_id))
    ]
    if not candidates:
        raise BotError(
            "plane_authorize_denied",
            "当前账号没有该 Plane 工作区的绑定",
            details={"reason": "not_member"},
        )
    latest = max(candidates, key=lambda link: link.updated_at or link.created_at or datetime.min)
    return str(latest.plane_user_id)


async def resolve_workspace(db: AsyncSession, *, user: User, workspace_id: str) -> dict[str, Any]:
    """读取 Plane 工作区的 slug 与名称，供自动接入实例时回填。

    Args:
        db: 调用方事务的数据库会话。
        user: 已绑定该工作区的 Synlora 用户。
        workspace_id: Plane 工作区 ID。

    Returns:
        ``{"workspace_id", "workspace_slug", "workspace_name"}``。

    Raises:
        BotError: 没有该工作区绑定、Plane 不可达或响应不完整。
    """
    plane_user_id = await resolve_plane_user_id(db, user, workspace_id)
    headers = {
        "Authorization": f"Bearer {_service_token()}",
        "X-Plane-User-ID": plane_user_id,
    }
    try:
        async with httpx.AsyncClient(timeout=PLANE_BOT_TIMEOUT_SECONDS, follow_redirects=False) as client:
            response = await client.get(_workspace_url(workspace_id), headers=headers)
    except httpx.HTTPError as exc:
        raise BotError("plane_unavailable", "Plane 服务不可达") from exc
    if response.status_code >= 400:
        raise BotError(
            "plane_unavailable",
            f"Plane 工作区解析失败（HTTP {response.status_code}）",
        )
    body = _json_body(response)
    if not body.get("workspace_id") or not body.get("slug"):
        raise BotError("plane_unavailable", "Plane 工作区响应不完整")
    return {
        "workspace_id": str(body["workspace_id"]),
        "workspace_slug": str(body["slug"]),
        "workspace_name": str(body.get("name") or ""),
    }


async def list_manageable_workspaces(db: AsyncSession, *, user: User) -> list[dict[str, Any]]:
    """读取当前 Synlora 账号在已关联 Plane 身份下可管理的工作区。"""
    from yuxi.repositories.plane_account_link_repository import PlaneAccountLinkRepository

    links = await PlaneAccountLinkRepository(db).list_for_synlora_user(int(user.id))
    linked_workspace_ids = {str(link.plane_workspace_id or "") for link in links if link.plane_workspace_id}
    plane_user_ids = list(dict.fromkeys(str(link.plane_user_id) for link in links if link.plane_user_id))
    if not linked_workspace_ids or not plane_user_ids:
        return []
    merged: dict[str, dict[str, Any]] = {}
    for plane_user_id in plane_user_ids:
        headers = {
            "Authorization": f"Bearer {_service_token()}",
            "X-Plane-User-ID": plane_user_id,
        }
        try:
            async with httpx.AsyncClient(timeout=PLANE_BOT_TIMEOUT_SECONDS, follow_redirects=False) as client:
                response = await client.get(f"{_service_root_url()}/workspaces/", headers=headers)
        except httpx.HTTPError as exc:
            raise BotError("plane_unavailable", "Plane 服务不可达") from exc
        if response.status_code >= 400:
            raise _command_error(response)
        body = _json_body(response)
        for item in body.get("workspaces") or []:
            if not isinstance(item, dict):
                continue
            workspace_id = str(item.get("workspace_id") or "")
            if workspace_id in linked_workspace_ids:
                merged[workspace_id] = item
    return sorted(
        merged.values(),
        key=lambda item: (str(item.get("workspace_name") or ""), str(item.get("workspace_slug") or "")),
    )


async def workspace_management(
    db: AsyncSession,
    *,
    user: User,
    workspace_id: str,
    instance_id: str | None = None,
) -> dict[str, Any]:
    """读取一个 Plane 工作区的实时 Bot 管理视图。"""
    plane_user_id = await resolve_plane_user_id(db, user, workspace_id)
    headers = {
        "Authorization": f"Bearer {_service_token()}",
        "X-Plane-User-ID": plane_user_id,
    }
    try:
        async with httpx.AsyncClient(timeout=PLANE_BOT_TIMEOUT_SECONDS, follow_redirects=False) as client:
            params = {"instance_id": str(instance_id)} if instance_id else None
            response = await client.get(
                f"{_base_url(workspace_id)}/management/",
                headers=headers,
                params=params,
            )
    except httpx.HTTPError as exc:
        raise BotError("plane_unavailable", "Plane 服务不可达") from exc
    if response.status_code >= 400:
        raise _command_error(response)
    body = _json_body(response)
    if not isinstance(body.get("workspace"), dict) or not isinstance(body.get("bindings"), list):
        raise BotError("plane_unavailable", "Plane 管理视图响应不完整")
    return body


async def execute_workspace_command(
    db: AsyncSession,
    *,
    user: User,
    workspace_id: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    """调用 Plane 的工作区 Bot 生命周期命令。"""
    plane_user_id = await resolve_plane_user_id(db, user, workspace_id)
    response = await _post(
        url=f"{_base_url(workspace_id)}/commands/",
        plane_user_id=plane_user_id,
        payload=payload,
    )
    if response.status_code >= 400:
        raise _command_error(response)
    body = _json_body(response)
    if not isinstance(body.get("binding"), dict):
        raise BotError("plane_unavailable", "Plane 命令响应不完整")
    return body


async def _post(
    *,
    url: str,
    plane_user_id: str,
    payload: dict[str, Any],
    method: str = "POST",
) -> httpx.Response:
    headers = {
        "Authorization": f"Bearer {_service_token()}",
        "X-Plane-User-ID": plane_user_id,
        "Content-Type": "application/json",
    }
    try:
        async with httpx.AsyncClient(timeout=PLANE_BOT_TIMEOUT_SECONDS, follow_redirects=False) as client:
            return await client.request(method, url, headers=headers, json=payload)
    except httpx.HTTPError as exc:
        raise BotError("plane_unavailable", "Plane 服务不可达") from exc


def _json_body(response: httpx.Response) -> dict[str, Any]:
    try:
        body = response.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


async def authorize_ask(
    db: AsyncSession,
    *,
    user: User,
    workspace_id: str,
    instance_ids: list[str],
) -> dict[str, list[dict[str, Any]]]:
    """该 Plane 用户可问、可见的实例（只读）。

    Args:
        db: 数据库会话。
        user: 当前 Synlora 用户。
        workspace_id: 实例绑定的 Plane 工作区。
        instance_ids: 待判定的实例 ID，最多 50 个。

    Returns:
        ``{"allowed": [...], "denied": [...]}``。

    Raises:
        BotError: Plane 不可达或未配置。
    """
    if not instance_ids:
        return {"allowed": [], "denied": []}
    if len(instance_ids) > MAX_ASK_INSTANCE_IDS:
        raise BotError("bot_invalid_request", f"一次最多判定 {MAX_ASK_INSTANCE_IDS} 个实例")
    cache_key = f"bot:ask:{user.uid}:{workspace_id}"
    cached = cache_get(cache_key, ttl_seconds=AUTHORIZE_ASK_CACHE_SECONDS)
    if isinstance(cached, dict):
        allowed = {str(item.get("instance_id")) for item in cached.get("allowed", [])}
        denied = {str(item.get("instance_id")) for item in cached.get("denied", [])}
        if set(instance_ids) <= (allowed | denied):
            return {
                "allowed": [item for item in cached.get("allowed", []) if item.get("instance_id") in instance_ids],
                "denied": [item for item in cached.get("denied", []) if item.get("instance_id") in instance_ids],
            }
    plane_user_id = await resolve_plane_user_id(db, user, workspace_id)
    response = await _post(
        url=f"{_base_url(workspace_id)}/authorize-ask/",
        plane_user_id=plane_user_id,
        payload={"instance_ids": list(instance_ids)},
    )
    if response.status_code == 403:
        body = _json_body(response)
        if body.get("reason") == "not_member":
            return {
                "allowed": [],
                "denied": [{"instance_id": str(item), "reason": "not_member"} for item in instance_ids],
            }
    if response.status_code >= 500 or response.status_code in (401, 404):
        raise BotError("plane_unavailable", "Plane 授权服务不可用")
    if response.status_code >= 400:
        raise BotError("plane_unavailable", "Plane 授权服务返回异常")
    body = _json_body(response)
    result = {
        "allowed": [item for item in body.get("allowed", []) if isinstance(item, dict)],
        "denied": [item for item in body.get("denied", []) if isinstance(item, dict)],
    }
    cache_set(cache_key, result, ttl_seconds=AUTHORIZE_ASK_CACHE_SECONDS)
    return result


async def authorize_run(
    db: AsyncSession,
    *,
    user: User,
    workspace_id: str,
    instance_id: str,
    bot_slug: str,
    kind: str,
    request_id: str,
    target: dict[str, Any] | None = None,
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """为一次运行签发 grant；失败即不运行。

    Returns:
        Plane 返回的 grant：``run_grant_id``、``context_id``、``context_token``、``mcp_token``、
        ``research_context``、``plane_mcp``、``expires_at``。

    Raises:
        BotError: ``plane_authorize_denied``（带 reason）、``bot_grant_in_flight``（并发授权超限，
            可重试）、``bot_request_conflict``、``bot_run_busy``（未知 409）或 ``plane_unavailable``。
    """
    plane_user_id = await resolve_plane_user_id(db, user, workspace_id)
    payload: dict[str, Any] = {
        "instance_id": str(instance_id),
        "bot_slug": bot_slug,
        "kind": kind,
        "request_id": request_id,
    }
    if target:
        payload["target"] = target
    if params:
        payload["params"] = params
    response = await _post(
        url=f"{_base_url(workspace_id)}/authorize-run/",
        plane_user_id=plane_user_id,
        payload=payload,
    )
    body = _json_body(response)
    if response.status_code == 403:
        raise BotError(
            "plane_authorize_denied",
            "Plane 拒绝了本次运行授权",
            details={"reason": str(body.get("reason") or "not_member")},
        )
    if response.status_code == 409:
        # Plane 用 code 区分并发授权超限与请求冲突；未知 409 仍按 bot_run_busy 处理，不可重试。
        plane_code = str(body.get("code") or "")
        if plane_code == "grant_in_flight":
            raise BotError(
                "bot_grant_in_flight",
                "该实例的并发授权已达上限，请稍后再试",
            )
        if plane_code == "bot_request_conflict":
            raise BotError(
                "bot_request_conflict",
                "Plane 授权请求与已有授权冲突",
            )
        raise BotError("bot_run_busy", "Plane 返回未知冲突，本次未运行")
    if response.status_code >= 400:
        raise BotError("plane_unavailable", "Plane 授权服务不可用")
    grant = body.get("grant") if isinstance(body.get("grant"), dict) else body
    if not isinstance(grant, dict) or not grant.get("run_grant_id"):
        raise BotError("plane_unavailable", "Plane 授权响应不完整")
    return grant


async def bind_instance(
    db: AsyncSession,
    *,
    user: User,
    workspace_id: str,
    payload: dict[str, Any],
) -> None:
    """写入或更新工作区绑定；失败由调用方进入重试队列。"""
    plane_user_id = await resolve_plane_user_id(db, user, workspace_id)
    response = await _post(
        url=f"{_base_url(workspace_id)}/bind/",
        plane_user_id=plane_user_id,
        payload=payload,
        method="PUT",
    )
    if response.status_code >= 400:
        body = _json_body(response)
        raise BotError(
            "plane_unavailable",
            f"Plane 绑定写入失败（HTTP {response.status_code}）",
            details={"reason": str(body.get("reason") or body.get("error_code") or "")},
        )


async def settle_run(
    db: AsyncSession,
    *,
    user: User,
    workspace_id: str,
    run_grant_id: str,
    status: str,
    item_id: str,
) -> None:
    """终态撤销 grant 与连接；接口幂等，失败由调用方重试。"""
    plane_user_id = await resolve_plane_user_id(db, user, workspace_id)
    response = await _post(
        url=f"{_base_url(workspace_id)}/runs/{run_grant_id}/settle/",
        plane_user_id=plane_user_id,
        payload={"status": status, "item_id": str(item_id)},
    )
    if response.status_code >= 400:
        raise BotError("plane_unavailable", f"Plane 结算失败（HTTP {response.status_code}）")


async def sync_subscriptions(
    db: AsyncSession,
    *,
    user: User,
    workspace_id: str,
    subscriptions: list[dict[str, Any]],
) -> None:
    """同步事件订阅（按实例幂等替换）。"""
    if len(subscriptions) > MAX_SUBSCRIPTIONS:
        raise BotError("bot_invalid_request", f"订阅最多 {MAX_SUBSCRIPTIONS} 条")
    plane_user_id = await resolve_plane_user_id(db, user, workspace_id)
    response = await _post(
        url=f"{_base_url(workspace_id)}/subscriptions/",
        plane_user_id=plane_user_id,
        payload={"subscriptions": subscriptions},
        method="PUT",
    )
    if response.status_code >= 400:
        raise BotError("plane_unavailable", f"Plane 订阅同步失败（HTTP {response.status_code}）")


def log_call_failure(kind: str, error: Exception) -> None:
    """记录对 Plane 调用失败的稳定摘要（不含凭据）。"""
    logger.warning("bot plane call failed: kind=%s error=%s", kind, type(error).__name__)


BOT_SCOPES_SCHEMA_VERSION = "research-bot-scopes.v2"


def bot_scopes_error(response: httpx.Response) -> BotError:
    """把组织范围端点的错误映射成可判定的范围错误码。

    Args:
        response: Plane 的错误响应。

    Returns:
        区分小组引用错误、越权与上游不可用的 ``BotError``；权限类错误一律按越权处理，
        不再推断成「小组无管理权」，也不把工作区级 404 误报成实例不存在。
    """
    body = _json_body(response)
    details = body.get("details") if isinstance(body.get("details"), dict) else {}
    code = str(body.get("error_code") or body.get("code") or "")
    message = str(body.get("message") or "Plane 拒绝读取组织范围")
    if code == "org_unit_not_found":
        return BotError(
            "bot_scope_invalid",
            "小组不存在或不在当前工作区",
            details={"missing": [str(item) for item in details.get("missing") or []]},
            status_code=422,
        )
    if code in {"org_unit_id_invalid", "org_unit_ids_too_many"}:
        return BotError("bot_scope_invalid", message, status_code=422)
    if code == "research_workspace_not_found":
        return BotError("bot_forbidden", "该 Plane 工作区不存在或当前账号未加入", status_code=403)
    if code in {"research_module_disabled", "research_module_not_enabled", "research_submodule_disabled"}:
        return BotError("plane_unavailable", "Plane 科研模块未启用", status_code=503)
    if response.status_code == 403:
        denied = [str(item) for item in details.get("denied") or []]
        return BotError(
            "bot_forbidden",
            message,
            details={"denied": denied} if denied else None,
            status_code=403,
        )
    if response.status_code in (400, 422):
        return BotError("bot_invalid_request", message, status_code=response.status_code)
    return BotError("plane_unavailable", "Plane 组织范围服务不可用", status_code=503)


def validated_bot_scopes_body(response: httpx.Response) -> dict[str, Any]:
    """校验组织范围响应体：版本、权限判定与行政人员判定字段必须齐全。

    Args:
        response: Plane 的成功响应。

    Returns:
        通过校验的响应体。

    Raises:
        BotError: 版本不符或缺少 ``authority``／``is_research_member``，按
            ``plane_unavailable`` 显式失败，不把不完整响应当成「非行政人员」。
    """
    body = _json_body(response)
    if (
        body.get("schema_version") != BOT_SCOPES_SCHEMA_VERSION
        or not isinstance(body.get("authority"), dict)
        or not isinstance(body.get("is_research_member"), bool)
    ):
        raise BotError("plane_unavailable", "Plane 组织范围响应不完整")
    return body


async def fetch_bot_scopes(
    db: AsyncSession,
    *,
    user: User,
    workspace_id: str,
    org_unit_ids: list[str] | None = None,
) -> dict[str, Any]:
    """读取调用者在 Plane 工作区的组织身份、可管理小组与主 PI 判定。

    Args:
        db: 调用方事务的数据库会话。
        user: 已绑定该工作区的 Synlora 用户。
        workspace_id: Plane 工作区 ID。
        org_unit_ids: 需要一并读取成员的小组；仅可管理的小组会被返回。

    Returns:
        ``research-bot-scopes.v2`` 响应体，含 ``is_research_member`` 行政人员判定。

    Raises:
        BotError: 没有该工作区绑定、Plane 不可达或响应不完整（含版本不符）。
    """
    plane_user_id = await resolve_plane_user_id(db, user, workspace_id)
    headers = {
        "Authorization": f"Bearer {_service_token()}",
        "X-Plane-User-ID": plane_user_id,
    }
    params = {"org_unit_ids": ",".join(str(item) for item in org_unit_ids)} if org_unit_ids else None
    try:
        async with httpx.AsyncClient(timeout=PLANE_BOT_TIMEOUT_SECONDS, follow_redirects=False) as client:
            response = await client.get(_bot_scopes_url(workspace_id), headers=headers, params=params)
    except httpx.HTTPError as exc:
        raise BotError("plane_unavailable", "Plane 服务不可达") from exc
    if response.status_code >= 400:
        raise bot_scopes_error(response)
    return validated_bot_scopes_body(response)
