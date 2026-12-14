"""Plane 科研空间树读取端点（Synlora 前端使用，不属于 Plane 兼容面）。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from server.utils.auth_middleware import get_current_user, get_db
from yuxi.services.plane_data_reference_service import (
    PlaneDataReferenceError,
    read_data_node_preview,
)
from yuxi.services.plane_research_space_service import get_research_space_tree
from yuxi.services.plane_workspace_tree_service import PlaneWorkspaceTreeError, get_workspace_tree
from yuxi.storage.postgres.models_business import User

plane_workspace = APIRouter(prefix="/v1/plane", tags=["plane-workspace"])


@plane_workspace.get("/workspace-tree")
async def read_workspace_tree(
    thread_id: str = Query(..., min_length=1, max_length=64),
    scope: str | None = Query(None),
    tree_version: int | None = Query(None, ge=1),
    depth: int = Query(3, ge=1, le=4),
    refresh: bool = Query(False),
    user: User | None = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """读取当前线程可见的 Plane 科研空间树。"""
    if user is None:
        raise HTTPException(401, "请登录后再访问")
    try:
        return await get_workspace_tree(
            db,
            thread_id=thread_id,
            user=user,
            scope=scope,
            tree_version=tree_version,
            depth=depth,
            refresh=refresh,
        )
    except PlaneWorkspaceTreeError as exc:
        raise HTTPException(
            exc.status_code,
            detail={"code": exc.code, "message": exc.message, **exc.details},
        ) from exc


@plane_workspace.get("/data-nodes/{node_id}/preview", response_model=None)
async def preview_data_node(
    node_id: str,
    version: int | None = Query(None, ge=1),
    user: User | None = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Response | dict:
    """读取 Plane 数据节点原件并渲染为预览。"""
    if user is None:
        raise HTTPException(401, "请登录后再访问")
    try:
        result = await read_data_node_preview(db, user, node_id=node_id, version=version)
    except PlaneDataReferenceError as exc:
        raise HTTPException(
            exc.status_code,
            detail={"code": exc.code, "message": exc.message},
        ) from exc
    if isinstance(result, dict):
        filename = str(result.pop("filename", "") or "")
        headers = {
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        }
        if filename:
            from urllib.parse import quote

            headers["X-Yuxi-Preview-Filename"] = quote(filename, safe="")
        return JSONResponse(result, headers=headers)
    result.headers["Cache-Control"] = "private, no-store"
    result.headers["X-Content-Type-Options"] = "nosniff"
    return result


@plane_workspace.get("/research-space")
async def read_research_space(
    scope: str | None = Query(None),
    tree_version: int | None = Query(None, ge=1),
    depth: int = Query(3, ge=1, le=4),
    refresh: bool = Query(False),
    user: User | None = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """读取当前用户可见的 Plane 科研空间树（不依赖具体会话）。"""
    if user is None:
        raise HTTPException(401, "请登录后再访问")
    try:
        return await get_research_space_tree(
            db,
            user=user,
            scope=scope,
            tree_version=tree_version,
            depth=depth,
            refresh=refresh,
        )
    except PlaneWorkspaceTreeError as exc:
        raise HTTPException(
            exc.status_code,
            detail={"code": exc.code, "message": exc.message, **exc.details},
        ) from exc
