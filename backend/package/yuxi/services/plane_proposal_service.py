"""Plane 研究提案：提案工具结果的归一投影。

``plane_prepare_research_operation`` 的结果是 Plane 的提案投影（见 Plane
``proposal_projection``）。本模块把它收敛为 ``research/operation`` 事件负载，供
Plane Dock 与 Synlora 前端渲染同一张提案卡；是否执行由用户在卡片上决定，
宿主后端再调用 Plane 的执行 / 取消工具。
"""

from __future__ import annotations

import json
from typing import Any

OPERATION_EVENT = "research/operation"
# 事件只带渲染与确认需要的字段；preconditions、effects 等留在工具结果里。
OPERATION_FIELDS = (
    "operation_id",
    "action",
    "status",
    "proposal_hash",
    "expires_at",
    "chain_id",
    "node_id",
    "stage_id",
    "stage_code",
    "target",
    "payload",
    "allowed_actions",
    "execution_mode",
    "url",
)


def parse_research_operation(content: str | None) -> dict[str, Any] | None:
    """解析提案工具结果；不是提案投影（含失败结果）时返回 None。"""
    text = str(content or "").strip()
    if not text.startswith("{"):
        return None
    try:
        value = json.loads(text)
    except ValueError:
        return None
    if not isinstance(value, dict) or value.get("ok") is False:
        return None
    return value if str(value.get("operation_id") or value.get("id") or "") else None


def research_operation_payload(operation: dict[str, Any]) -> dict[str, Any]:
    """把 Plane 提案投影收敛为 ``research/operation`` 事件负载。"""
    payload: dict[str, Any] = {key: operation[key] for key in OPERATION_FIELDS if operation.get(key) is not None}
    payload["workspace_slug"] = str((operation.get("parent") or {}).get("workspace_slug") or "")
    payload["source_ref_count"] = len(operation.get("source_refs") or [])
    return payload
