"""Plane 数据引用与产物回流（DH-M5 写路径）。

Agent 仍然只装配只读数据工具；本模块在服务端读取工具结果，把固定资产版本
引用写回 Plane（``plane_record_data_citation``），并在交付产物后创建
``DATA_PRODUCT``（``plane_create_data_product``）。写调用使用线程级 MCP 凭证，
不进入 Agent 工具面，因此不需要人工审批。
"""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID, uuid5

from yuxi.services.plane_mcp_client import PlaneMcpError, PlaneUnifiedMcpClient, load_plane_mcp_token
from yuxi.utils.logging_config import logger

DATA_TOOL_NAMES = frozenset({"plane_read_instrument_data", "plane_get_data_asset"})
SOURCE_NAMESPACE = UUID("6f1f6f6a-6f6a-4f6a-9f6a-6f6a6f6a6f6d")


def parse_tool_result(content: str | None) -> dict[str, Any] | None:
    """解析 Plane MCP 工具的 JSON 文本结果；非对象或解析失败返回 None。"""
    text = str(content or "").strip()
    if not text.startswith("{"):
        return None
    try:
        value = json.loads(text)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def _append(citations: list[dict[str, Any]], seen: set[str], citation: dict[str, Any]) -> None:
    revision_id = str(citation.get("asset_revision_id") or citation.get("revision_id") or "").strip()
    if not revision_id:
        return
    try:
        UUID(revision_id)
    except ValueError:
        return
    version = citation.get("asset_version") or citation.get("revision_number")
    key = f"{revision_id}:{version or ''}"
    if key in seen:
        return
    seen.add(key)
    citations.append(
        {
            "asset_revision_id": revision_id,
            "asset_version": int(version) if version else None,
            "excerpt": str(citation.get("excerpt") or "")[:2000],
            "title": str(citation.get("title") or citation.get("file_name") or ""),
        }
    )


def extract_data_citations(messages: Any) -> list[dict[str, Any]]:
    """从 Plane 数据工具结果中提取可回流的固定资产版本引用。

    与前端 ``messageProcessor`` 的展示口径一致：只认成功的
    ``plane_read_instrument_data`` / ``plane_get_data_asset`` 结果；引用没有
    ``asset_revision_id`` 时跳过（例如外部 SpecLabOS 引用），不伪造资产。
    """
    citations: list[dict[str, Any]] = []
    seen: set[str] = set()
    for message in messages or []:
        metadata = getattr(message, "extra_metadata", None) or {}
        name = str(metadata.get("tool_name") or "").lower()
        if name not in DATA_TOOL_NAMES:
            continue
        if getattr(message, "execution_status", None) not in {"completed", "failed"}:
            continue
        parsed = parse_tool_result(getattr(message, "content", None))
        if not parsed or parsed.get("ok") is False:
            continue
        data = parsed.get("data")
        if not isinstance(data, dict):
            continue
        if name == "plane_read_instrument_data":
            citation = data.get("citation")
            if isinstance(citation, dict):
                _append(citations, seen, citation)
        else:
            asset = data.get("asset")
            if isinstance(asset, dict):
                _append(citations, seen, asset)
    return citations


def thread_source_id(thread_id: str) -> str:
    """线程级稳定 source_id：同一会话重复引用同一资产时保持幂等。"""
    return str(uuid5(SOURCE_NAMESPACE, f"synlora-thread:{thread_id}"))


async def _client_for(thread_id: str, plane_mcp: dict[str, Any]) -> PlaneUnifiedMcpClient:
    url = str((plane_mcp or {}).get("url") or "")
    token = await load_plane_mcp_token(thread_id)
    if not url or not token:
        raise PlaneMcpError("Plane MCP 凭证缺失，无法回流数据引用")
    return PlaneUnifiedMcpClient(url=url, token=token)


async def record_data_citations(
    thread_id: str,
    run_id: str,
    messages: Any,
    *,
    plane_mcp: dict[str, Any],
    workspace_slug: str,
) -> int:
    """把工具结果中的数据引用写回 Plane；单个失败不阻断其余引用。"""
    citations = extract_data_citations(messages)
    if not citations:
        return 0
    client = await _client_for(thread_id, plane_mcp)
    source_id = thread_source_id(thread_id)
    recorded = 0
    for citation in citations:
        arguments: dict[str, Any] = {
            "workspace_slug": workspace_slug,
            "asset_revision_id": citation["asset_revision_id"],
            "source_type": "SYNLORA",
            "source_id": source_id,
            "run_id": str(run_id or "")[:128],
            "excerpt": citation["excerpt"],
        }
        if citation["asset_version"]:
            arguments["asset_version"] = citation["asset_version"]
        try:
            await client.call_tool("plane_record_data_citation", arguments)
            recorded += 1
        except PlaneMcpError as exc:
            logger.warning(
                f"plane data citation backflow failed thread={thread_id} "
                f"asset={citation['asset_revision_id']} error={exc}"
            )
    return recorded


async def create_data_product(
    thread_id: str,
    *,
    plane_mcp: dict[str, Any],
    workspace_slug: str,
    chain_id: str,
    title: str,
    summary: str,
    input_asset_ids: list[str],
    run_id: str,
) -> dict[str, Any] | None:
    """把交付产物登记为 DATA_PRODUCT；失败只告警，不影响交付状态。"""
    try:
        client = await _client_for(thread_id, plane_mcp)
        raw = await client.call_tool(
            "plane_create_data_product",
            {
                "workspace_slug": workspace_slug,
                "chain_id": chain_id,
                "title": str(title or "")[:255],
                "summary": str(summary or "")[:20000],
                "input_asset_ids": list(input_asset_ids or [])[:50],
                "run_id": str(run_id or "")[:128],
            },
        )
    except PlaneMcpError as exc:
        logger.warning(f"plane data product backflow failed thread={thread_id} error={exc}")
        return None
    parsed = parse_tool_result(raw)
    product = parsed.get("product") if isinstance(parsed, dict) else None
    return product if isinstance(product, dict) else None
