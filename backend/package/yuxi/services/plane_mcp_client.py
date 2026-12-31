"""Plane 统一 MCP 客户端：按 run 短期凭证调用 Plane 只读工具面。

Plane 在 Agent Dock 会话创建时签发 `pum_` 前缀短期 token（60 分钟），经
`X-Plane-MCP-Token` 请求头随消息传入；本方不落库，仅写入带 TTL 的 Redis
（会话级键，随每轮消息刷新）。工具面只暴露只读工具（`PLANE_READ_ONLY_TOOLS`
前缀集合）——写工具不经审批通道放行，直接不装配。
"""

from __future__ import annotations

import json
from typing import Any
from urllib.parse import urlsplit

import httpx
from langchain_core.tools import StructuredTool
from pydantic import create_model
from pydantic.fields import FieldInfo
from yuxi.services.plane_context_service import DATA_PROPOSAL_TOOL, SYSTEM_READ_TOOLS
from yuxi.services.run_queue_service import get_redis_client
from yuxi.utils.logging_config import logger

MCP_PROTOCOL_VERSION = "2025-03-26"
CALL_TIMEOUT_SECONDS = 120.0
TOKEN_TTL_SECONDS = 90 * 60
PLANE_WEEKLY_REPORT_TOKEN_HEADER = "X-Weekly-Report-Token"
WEEKLY_REPORT_BOT_TOOL_NAMES = (
    "get_weekly_report_context",
    "prepare_weekly_report_operation",
    "execute_weekly_report_operation",
    "get_weekly_report_operation",
    "preview_weekly_report_change",
    "request_weekly_report_change",
    "list_weekly_report_changes",
    "get_weekly_report_change",
    "withdraw_weekly_report_change",
)
PLANE_WEEKLY_REPORT_EXECUTE_TOOL = "execute_weekly_report_operation"
PLANE_WEEKLY_REPORT_APPROVAL_TOOL_NAMES = frozenset(
    {
        PLANE_WEEKLY_REPORT_EXECUTE_TOOL,
        "request_weekly_report_change",
        "withdraw_weekly_report_change",
    }
)
WEEKLY_REPORT_TOOL_ARGUMENT_HINTS = {
    "preview_weekly_report_change": (
        "参数：kind 为 PERIOD_MAPPING 或 VOID；items 每项用 source_period_key（或 report_id），"
        "PERIOD_MAPPING 还要 target_period_key；不要用 period_key 或 from_period_key。"
    ),
    "request_weekly_report_change": (
        "参数：client_request_id、kind、reason_code、reason；items 每项用 source_period_key（或 report_id），"
        "PERIOD_MAPPING 还要 target_period_key，且每项必须带 preview 返回的 expected_revision；"
        "不要用 period_key 或 from_period_key。"
    ),
    "list_weekly_report_changes": "可选参数：status、report_id、client_request_id、limit。",
    "get_weekly_report_change": "参数二选一：change_request_id 或 client_request_id。",
    "withdraw_weekly_report_change": "参数：change_request_id。",
}
# 只读工具名前缀：与老平台 Permission.ALLOW 集合对齐。
PLANE_READ_ONLY_PREFIXES = (
    "plane_list_",
    "plane_get_",
    "plane_read_",
    "plane_search_",
)
# 提案执行只由用户在提案卡上确认后触发；Data Agent 开启时不进 Agent 工具面。
PLANE_PROPOSAL_EXECUTE_TOOL = "plane_execute_research_operation"
# 显式允许装配的 Plane 写工具。只有 PLANE_WRITE_TOOLS_ENABLED 开启、且会话
# allowed_tools 明确包含时才会进入工具面；执行前由审批中间件拦截确认。
PLANE_WRITE_TOOL_NAMES = frozenset(
    {
        "plane_prepare_file_upload",
        "plane_upload_file_chunk",
        "plane_complete_file_upload",
        "plane_upload_markdown",
        "plane_prepare_research_operation",
        "plane_get_research_operation",
        "plane_execute_research_operation",
        "plane_get_write_result",
        "plane_edit_repository_file",
        "plane_link_data",
        "plane_request_index",
    }
)
# 服务端回流专用写工具：由后端用线程 MCP 凭证直接调用，不进入 Agent 工具面，
# 因此不需要（也不应该）走人工审批。
PLANE_SERVER_WRITE_TOOL_NAMES = frozenset(
    {
        "plane_record_data_access",
        "plane_record_data_citation",
        "plane_create_data_product",
    }
)


class PlaneMcpError(Exception):
    """Plane MCP 调用失败；``error`` 保留服务端错误对象供调用方分类。"""

    def __init__(self, message: str, error: dict[str, Any] | None = None):
        super().__init__(message)
        self.error = error


def _token_key(thread_id: str) -> str:
    return f"plane:mcp:{thread_id}"


def _weekly_report_token_key(thread_id: str) -> str:
    return f"plane:weekly-report:{thread_id}"


async def store_plane_mcp_token(thread_id: str, token: str) -> None:
    """缓存会话级 MCP 短期凭证（TTL 覆盖 Plane 侧 60 分钟有效期）。"""
    if not token:
        return
    redis = await get_redis_client()
    await redis.set(_token_key(thread_id), token, ex=TOKEN_TTL_SECONDS)


async def store_plane_weekly_report_token(thread_id: str, token: str) -> None:
    """缓存单次 Bot 运行的周报令牌；只写 Redis，不进入运行或事项持久化。"""
    if not token:
        return
    redis = await get_redis_client()
    await redis.set(_weekly_report_token_key(thread_id), token, ex=TOKEN_TTL_SECONDS)


async def load_plane_mcp_token(thread_id: str) -> str:
    """读取会话当前 MCP 凭证（无或过期返回空串）。"""
    redis = await get_redis_client()
    raw = await redis.get(_token_key(thread_id))
    if raw is None:
        return ""
    return raw.decode() if isinstance(raw, bytes) else str(raw)


async def load_plane_weekly_report_token(thread_id: str) -> str:
    """读取当前运行的短期周报令牌；无或过期时返回空串。"""
    redis = await get_redis_client()
    raw = await redis.get(_weekly_report_token_key(thread_id))
    if raw is None:
        return ""
    return raw.decode() if isinstance(raw, bytes) else str(raw)


class PlaneUnifiedMcpClient:
    """Plane `/api/mcp/` 无状态 JSON-RPC 客户端。"""

    def __init__(
        self,
        url: str,
        token: str,
        timeout: float = 30.0,
        *,
        context_hash: str = "",
        token_header: str = "Authorization",
    ):
        self.url = url
        self.token = token
        self.timeout = timeout
        self.context_hash = context_hash
        self.token_header = token_header
        self._request_id = 0

    def _post(self, method: str, params: dict[str, Any] | None = None) -> httpx.Request:
        self._request_id += 1
        if self.context_hash:
            auth = {"X-Research-Context-Token": self.token, "X-Research-Context-Hash": self.context_hash}
        elif self.token_header == "Authorization":
            auth = {"Authorization": f"Bearer {self.token}"}
        else:
            auth = {self.token_header: self.token}
        return httpx.Request(
            "POST",
            self.url,
            headers={
                **auth,
                "MCP-Protocol-Version": MCP_PROTOCOL_VERSION,
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
            },
            json={"jsonrpc": "2.0", "id": self._request_id, "method": method, "params": params or {}},
        )

    async def _rpc(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                response = await client.send(self._post(method, params))
        except (httpx.HTTPError, httpx.InvalidURL, httpx.StreamError) as exc:
            raise PlaneMcpError(f"Plane MCP 服务不可达: {exc.__class__.__name__}") from exc
        if response.status_code == 401:
            raise PlaneMcpError("Plane MCP 凭证无效或已过期", error={"code": "plane_token_invalid"})
        if response.status_code >= 400:
            raise PlaneMcpError(f"Plane MCP 服务异常: HTTP {response.status_code}")
        body = _decode_mcp_body(response)
        if body.get("error"):
            error = body["error"]
            raise PlaneMcpError(
                f"Plane MCP 调用失败: {error}",
                error=error if isinstance(error, dict) else {"message": str(error)},
            )
        return body.get("result") or {}

    async def list_tools(self) -> list[dict[str, Any]]:
        """带 cursor 分页枚举全部工具定义。"""
        tools: list[dict[str, Any]] = []
        cursor: str | None = None
        for _ in range(20):
            params: dict[str, Any] = {}
            if cursor:
                params["cursor"] = cursor
            result = await self._rpc("tools/list", params)
            tools.extend(result.get("tools") or [])
            cursor = result.get("nextCursor")
            if not cursor:
                return tools
        raise PlaneMcpError("Plane MCP tools/list 分页过深")

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> str:
        """调用工具并返回文本结果（isError 时抛错）。"""
        text, _meta = await self.call_tool_with_meta(name, arguments)
        return text

    async def call_tool_with_meta(self, name: str, arguments: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        """调用工具并返回文本与不含正文的 MCP 元数据。"""
        result = await self._rpc("tools/call", {"name": name, "arguments": arguments or {}})
        if result.get("isError"):
            text = _result_text(result)
            error = {"message": text}
            try:
                parsed = json.loads(text)
            except (TypeError, ValueError):
                parsed = None
            if isinstance(parsed, dict):
                error = {**parsed, "message": str(parsed.get("message") or text)}
            raise PlaneMcpError(f"Plane MCP 工具 {name} 执行失败: {text}", error=error)
        meta = result.get("_meta") if isinstance(result.get("_meta"), dict) else {}
        return _result_text(result), _plane_timing_artifact(meta)


def _decode_mcp_body(response: httpx.Response) -> dict[str, Any]:
    """兼容 JSON 与 SSE 两种 MCP 响应封装。"""
    content_type = response.headers.get("content-type", "")
    if "text/event-stream" in content_type:
        for line in response.text.splitlines():
            if line.startswith("data:"):
                try:
                    return json.loads(line[5:].strip())
                except ValueError:
                    continue
        raise PlaneMcpError("Plane MCP SSE 响应不含有效数据")
    try:
        return response.json()
    except ValueError as exc:
        raise PlaneMcpError("Plane MCP 响应不是合法 JSON") from exc


def _result_text(result: dict[str, Any]) -> str:
    parts = [
        item.get("text", "")
        for item in result.get("content") or []
        if isinstance(item, dict) and item.get("type") == "text"
    ]
    return "\n".join(part for part in parts if part)


def _plane_timing_artifact(meta: dict[str, Any]) -> dict[str, Any]:
    """仅保留数值型 Plane 服务端计时，避免把任意元数据传入 ToolMessage。"""
    if not isinstance(meta, dict):
        return {}
    timing = meta.get("plane_timing")
    if not isinstance(timing, dict):
        return {}
    allowed = {
        "server_ms",
        "item_count",
        "concurrency",
        "batch_wait_ms",
        "lookup_ms_sum",
        "content_ms_sum",
        "failed_items",
        "timeout_items",
    }
    normalized = {
        key: value
        for key, value in timing.items()
        if key in allowed and isinstance(value, int | float) and not isinstance(value, bool)
    }
    return {"plane_timing": normalized} if normalized else {}


def _write_tools_enabled() -> bool:
    """Return whether Plane write tools may be assembled for this deployment."""
    from yuxi.services.plane_auth_service import plane_config

    return bool(getattr(plane_config, "plane_write_tools_enabled", False))


def _is_assemblable(name: str, allowed: set[str]) -> bool:
    """Return whether one Plane MCP tool may enter this session's tool surface."""
    if allowed and name not in allowed:
        return False
    if name.startswith(PLANE_READ_ONLY_PREFIXES):
        return True
    if name == PLANE_PROPOSAL_EXECUTE_TOOL and _data_agent_enabled():
        return False
    return _write_tools_enabled() and name in PLANE_WRITE_TOOL_NAMES


def _data_agent_enabled() -> bool:
    """Return whether the Data Agent proposal surface is enabled for this deployment."""
    from yuxi.services.plane_auth_service import plane_config

    return bool(getattr(plane_config, "plane_data_agent_enabled", False))


def _requires_approval(name: str) -> bool:
    """写工具默认需要审批。

    Data Agent 开启时提案本身不再单独审批：它只创建不可变提案、不修改业务数据，
    确认动作发生在提案卡上。
    """
    if name not in PLANE_WRITE_TOOL_NAMES:
        return False
    return not (_data_agent_enabled() and name == DATA_PROPOSAL_TOOL)


def _uuid_hint(prop: dict[str, Any]) -> str:
    """返回 format=uuid 约束的说明文字；无该约束返回空串。"""
    if prop.get("format") == "uuid":
        return "必须填 UUID，不能填名称"
    items = prop.get("items")
    if isinstance(items, dict) and items.get("format") == "uuid":
        return "每个元素都必须填 UUID，不能填名称"
    return ""


def _prop_annotation(prop: dict[str, Any], *, required: bool = False):
    """把单个 JSON Schema 属性映射为 (注解, FieldInfo)；复杂类型宽容降级。

    default 必须在 FieldInfo 构造时给定：构造后改写 default 不会被
    create_model 采纳（pydantic v2 行为）。
    """
    prop_type = prop.get("type")
    description = str(prop.get("description") or "")[:200]
    # pydantic 模型不表达 format=uuid：把约束写进说明，否则模型会拿显示名去填 ID 类参数
    uuid_hint = _uuid_hint(prop)
    if uuid_hint:
        description = f"{description}（{uuid_hint}）" if description else uuid_hint
    default = ... if required else prop.get("default", None)
    constraints: dict[str, Any] = {}
    if prop.get("minLength") is not None:
        constraints["min_length"] = prop["minLength"]
    if prop.get("maxLength") is not None:
        constraints["max_length"] = prop["maxLength"]
    if prop.get("minimum") is not None:
        constraints["ge"] = prop["minimum"]
    if prop.get("maximum") is not None:
        constraints["le"] = prop["maximum"]

    enum_values = prop.get("enum")
    if isinstance(enum_values, list) and enum_values and prop_type in ("string", None):
        from typing import Literal

        literal = Literal[tuple(str(value) for value in enum_values)]  # type: ignore[valid-type]
        return literal, FieldInfo(default=default, description=description)
    if prop_type == "string":
        return str, FieldInfo(default=default, description=description, **constraints)
    if prop_type == "integer":
        return int, FieldInfo(default=default, description=description, **constraints)
    if prop_type == "number":
        return float, FieldInfo(default=default, description=description, **constraints)
    if prop_type == "boolean":
        return bool, FieldInfo(default=default, description=description)
    if prop_type == "array":
        return list, FieldInfo(default=default, description=description)
    # object / 未声明类型：宽容接受任意结构（嵌套 schema 不展开，模型按描述填写）
    return dict, FieldInfo(default=default, description=description)


def _build_args_schema(tool_def: dict[str, Any]) -> type | None:
    """把 MCP inputSchema 转换为 pydantic 模型（嵌套递归展开/enum/约束）。"""
    model_name = f"PlaneMcp_{tool_def.get('name') or 'tool'}"
    return _build_object_model(tool_def.get("inputSchema") or {}, model_name=model_name, depth=0)


def _build_object_model(schema: dict[str, Any], *, model_name: str, depth: int) -> type | None:
    """递归把 JSON Schema object 转换为 pydantic 模型；超深或无字段返回 None。"""
    properties = schema.get("properties") or {}
    if not isinstance(properties, dict) or not properties or depth > 3:
        return None
    required = set(schema.get("required") or [])
    fields: dict[str, tuple] = {}
    for key, prop in properties.items():
        if not isinstance(prop, dict):
            prop = {}
        if prop.get("type") == "object":
            nested = _build_object_model(prop, model_name=f"{model_name}_{key}", depth=depth + 1)
            if nested is not None:
                default = ... if key in required else prop.get("default", None)
                fields[key] = (nested, FieldInfo(default=default, description=str(prop.get("description") or "")[:200]))
                continue
        annotation, field_info = _prop_annotation(prop, required=key in required)
        fields[key] = (annotation, field_info)
    if not fields:
        return None
    try:
        return create_model(model_name, **fields)
    except (TypeError, ValueError):
        return None


async def build_plane_runtime_tools(
    thread_id: str, plane_mcp: dict[str, Any], *, system_context: dict[str, Any] | None = None
) -> list[StructuredTool]:
    """按会话凭证与授权范围装配 Plane 工具（失败降级为空集并告警）。"""
    token = await load_plane_mcp_token(thread_id)
    if not token:
        if system_context is not None:
            raise PlaneMcpError("科研系统 MCP 凭证缺失")
        logger.warning(f"plane mcp token missing, tools not loaded: thread={thread_id}")
        return []
    if system_context is not None and not system_context.get("context_hash"):
        raise PlaneMcpError("科研系统 MCP 缺少上下文哈希")
    client = PlaneUnifiedMcpClient(
        url=_resolved_plane_mcp_url(plane_mcp),
        token=token,
        timeout=CALL_TIMEOUT_SECONDS,
        **({"context_hash": system_context["context_hash"]} if system_context is not None else {}),
    )
    allowed = set(plane_mcp.get("allowed_tools") or [])
    try:
        tool_defs = await client.list_tools()
    except PlaneMcpError as exc:
        if system_context is not None:
            raise
        logger.warning(f"plane mcp tools/list failed, tools not loaded: {exc}")
        return []

    tools: list[StructuredTool] = []
    for tool_def in tool_defs:
        name = str(tool_def.get("name") or "")
        if system_context is not None:
            if name not in allowed or name not in SYSTEM_READ_TOOLS:
                continue
        elif not _is_assemblable(name, allowed):
            continue
        tools.append(_make_tool(client, tool_def, strict=system_context is not None))
    if system_context is not None and {tool.name for tool in tools} != allowed:
        raise PlaneMcpError("科研系统 MCP 未提供全部授权工具")
    return tools


async def build_plane_weekly_report_tools(
    thread_id: str,
    weekly_report: dict[str, Any],
    *,
    expected_url: str = "",
) -> list[StructuredTool]:
    """按单次周报授权装配固定工具面；缺令牌、地址或目录不完整时失败关闭。"""
    token = await load_plane_weekly_report_token(thread_id)
    if not token:
        raise PlaneMcpError("周报 MCP 凭证缺失")
    if (
        token != token.strip()
        or not token.isascii()
        or any(ord(character) < 33 or ord(character) > 126 for character in token)
        or not token.startswith("pwr_")
        or not 40 <= len(token) <= 128
    ):
        raise PlaneMcpError("周报 MCP 凭证格式无效")
    url = str(weekly_report.get("url") or "")
    if not url:
        url = str(expected_url or "")
    parsed = urlsplit(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise PlaneMcpError("周报 MCP 地址无效")
    if expected_url and url != expected_url:
        raise PlaneMcpError("周报 MCP 地址与上下文签发方不一致")
    allowed = [
        str(name) for name in weekly_report.get("allowed_tools") or [] if str(name) in WEEKLY_REPORT_BOT_TOOL_NAMES
    ]
    if not allowed or len(allowed) != len(set(allowed)):
        raise PlaneMcpError("周报 MCP 工具授权不完整")
    client = PlaneUnifiedMcpClient(
        url=url,
        token=token,
        timeout=CALL_TIMEOUT_SECONDS,
        token_header=PLANE_WEEKLY_REPORT_TOKEN_HEADER,
    )
    tool_defs = await client.list_tools()
    by_name = {str(tool_def.get("name") or ""): tool_def for tool_def in tool_defs}
    if not set(allowed) <= set(by_name):
        raise PlaneMcpError("周报 MCP 未提供全部授权工具")
    return [
        _make_tool(
            client,
            by_name[name],
            strict=True,
            requires_approval=name in PLANE_WEEKLY_REPORT_APPROVAL_TOOL_NAMES,
        )
        for name in allowed
    ]


def _make_tool(
    client: PlaneUnifiedMcpClient,
    tool_def: dict[str, Any],
    *,
    strict: bool = False,
    requires_approval: bool | None = None,
) -> StructuredTool:
    name = str(tool_def.get("name") or "")
    description = str(tool_def.get("description") or "")[:1000]
    needs_approval = _requires_approval(name) if requires_approval is None else requires_approval
    argument_hint = WEEKLY_REPORT_TOOL_ARGUMENT_HINTS.get(name)
    if argument_hint and argument_hint not in description:
        description = f"{description} {argument_hint}".strip()
    if needs_approval:
        description = f"{description} 该工具会写入 Plane，执行前需要用户确认。"
    elif name == DATA_PROPOSAL_TOOL:
        description = f"{description} 该工具只创建提案，不修改业务数据；执行需用户在提案卡上确认。"

    async def _call(**kwargs: Any) -> Any:
        """调用当前 MCP 工具，并仅对材料读取附带 Plane 计时产物。"""
        # 模型省略的可选参数会以 None 传入，剔除；嵌套参数经 pydantic 校验后
        # 是模型实例而非 dict，需 model_dump 才能进 JSON-RPC 序列化
        arguments = {
            key: (value.model_dump(exclude_none=True) if hasattr(value, "model_dump") else value)
            for key, value in kwargs.items()
            if value is not None
        }
        if name == "plane_read_resource":
            try:
                text, meta = await client.call_tool_with_meta(name, arguments)
            except PlaneMcpError as exc:
                if strict:
                    raise
                return json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), {}
            return text, _plane_timing_artifact(meta)
        try:
            return await client.call_tool(name, arguments)
        except PlaneMcpError as exc:
            if strict:
                raise
            return json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False)

    return StructuredTool.from_function(
        name=name,
        coroutine=_call,
        description=description,
        args_schema=_build_args_schema(tool_def),
        infer_schema=True,
        response_format="content_and_artifact" if name == "plane_read_resource" else "content",
        metadata={"requires_approval": needs_approval},
    )


def _resolved_plane_mcp_url(plane_mcp: dict[str, Any]) -> str:
    """优先使用已验证地址；持久化运行只保留适配器可重建的引用。"""
    url = str(plane_mcp.get("url") or "").strip()
    if url:
        return url
    from yuxi.services.plane_auth_service import plane_config

    base = (plane_config.plane_base_url or "").rstrip("/")
    if not base:
        raise PlaneMcpError("Plane MCP 地址未配置")
    return f"{base}/api/mcp/"
