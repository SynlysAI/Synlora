"""主会话的常驻 Bot 派发工具：``bot_start``、``bot_await``、``bot_status``、``bot_cancel``、``bot_draft``。

主会话不切换智能体：它只把任务派发给常驻 Bot，完整结果留在事项里，``bot_await`` 只回摘要与事项深链。
目录为空或 Plane 不可达时不挂载派发工具，主会话照常对话，不假装有 Bot。
"""

from __future__ import annotations

import asyncio
import hashlib
import time
from collections.abc import Awaitable, Callable
from typing import Annotated, Any

from deepagents.middleware._utils import append_to_system_message
from langchain.agents.middleware.types import AgentMiddleware, ContextT, ModelRequest, ModelResponse, ResponseT
from langchain_core.tools import StructuredTool
from langgraph.prebuilt.tool_node import ToolRuntime
from sqlalchemy import select

from yuxi.services.bot_cache import cache_get, cache_set
from yuxi.services.bot_config import AUTHORIZE_ASK_CACHE_SECONDS, bots_enabled
from yuxi.storage.postgres.manager import pg_manager
from yuxi.storage.postgres.models_business import User
from yuxi.utils.logging_config import logger

BOT_TASK_SYSTEM_PROMPT = """## 常驻 Bot

使用 `bot_start` 把需要独立完成、可以后台运行或需要长期跟进的任务交给常驻 Bot。
它立即返回 item_id 与 run_id；需要结果时调用 `bot_await(run_id)`，需要查看进度或取消时使用
`bot_status` 或 `bot_cancel`。

- intent 写清目标、上下文和期望输出；instance_id 必须选择下方可用项之一。
- 用户在消息里用 `@bot:<instance_id>` 点名某个 Bot；派发时把该 token 里的 instance_id 传给 `bot_start`。
- 派发后不要重复派发同一件事；Bot 忙碌时返回 busy，不隐藏排队。
- `bot_await` 只回摘要与事项深链，完整结果留在事项里；需要细节时让用户打开事项。
- 简单问题或少量直接工具调用不要派发。
- 不通过 shell、curl、HTTP API 或命令行间接调用 Bot。

Available bots:

{available_bots}"""

BOT_DRAFT_ONLY_SYSTEM_PROMPT = """## 常驻 Bot

当前还没有可派发的 Bot。用户需要创建 Bot 时，调用 `bot_draft` 生成草稿，
等待用户确认后再由界面创建；不要直接写数据库，也不要通过 shell、curl 或 HTTP API 绕过创建流程。"""

_TOOL_INPUT_SCHEMAS: dict[str, type] = {}


def _async_only_tool(*, name: str, coroutine: Callable[..., Awaitable[Any]], description: str) -> StructuredTool:
    """Bot 工具只在异步链路执行；仅声明 coroutine，同步调用由 LangChain 直接报错。"""
    tool = StructuredTool.from_function(
        name=name,
        coroutine=coroutine,
        description=description,
        args_schema=_TOOL_INPUT_SCHEMAS.get(name),
        infer_schema=True,
    )
    _TOOL_INPUT_SCHEMAS.setdefault(name, tool.args_schema)
    return tool


def _workspace_id_from_runtime(plane_runtime: dict[str, Any] | None) -> str:
    research = (plane_runtime or {}).get("research_context") or {}
    target = research.get("target") or {}
    return str(target.get("workspace_id") or research.get("workspace_id") or "")


async def _load_user(db, uid: str) -> User | None:
    return await db.scalar(select(User).where(User.uid == str(uid), User.is_deleted == 0))


def _tool_request_id(prefix: str, tool_call_id: str) -> str:
    digest = hashlib.sha256(str(tool_call_id).encode("utf-8")).hexdigest()[:40]
    return f"{prefix}:{digest}"


async def resolve_dispatchable_instances(*, uid: str, plane_runtime: dict[str, Any] | None) -> list[dict[str, Any]]:
    """解析当前主会话可派发的实例：Synlora 自身作用域加 Plane ``authorize-ask``。

    结果按 ``(uid, workspace)`` 缓存最多 30 秒；缓存只影响可见性延迟，不影响授权。
    """
    workspace_id = _workspace_id_from_runtime(plane_runtime)
    cache_key = f"bot:dispatch:{uid}:{workspace_id or '-'}"
    cached = cache_get(cache_key, ttl_seconds=AUTHORIZE_ASK_CACHE_SECONDS)
    if isinstance(cached, list):
        return [item for item in cached if isinstance(item, dict)]
    if not bots_enabled():
        return []

    from yuxi.services import bot_service

    rows: list[dict[str, Any]] = []
    try:
        async with pg_manager.get_async_session_context() as db:
            user = await _load_user(db, uid)
            if user is None:
                return []
            instances, _cursor = await bot_service.list_visible_instances(
                db,
                user=user,
                plane_workspace_id=workspace_id or None,
                limit=50,
            )
            for instance in instances:
                if instance.get("status") != "ACTIVE":
                    continue
                rows.append(
                    {
                        "instance_id": instance["instance_id"],
                        "bot_slug": instance["bot_slug"],
                        "name": (instance.get("display") or {}).get("name") or instance["bot_slug"],
                        "visibility": instance["visibility"],
                    }
                )
    except Exception:
        logger.warning("bot dispatch directory unavailable: uid=%s", uid, exc_info=True)
        return []

    cache_set(cache_key, rows, ttl_seconds=AUTHORIZE_ASK_CACHE_SECONDS)
    return rows


async def create_bot_task_middleware(parent_context) -> BotTaskMiddleware | None:
    """主会话运行开始时解析可派发实例；没有实例时仍挂创建草稿工具。"""
    if getattr(parent_context, "bot_runtime", None):
        return None
    if not bots_enabled():
        return None
    uid = str(getattr(parent_context, "uid", "") or "").strip()
    if not uid:
        return None
    instances = await resolve_dispatchable_instances(
        uid=uid,
        plane_runtime=getattr(parent_context, "plane_runtime", None),
    )
    return BotTaskMiddleware(parent_context=parent_context, instances=instances)


class BotTaskMiddleware(AgentMiddleware[Any, ContextT, ResponseT]):
    """挂载 Bot 派发工具并把可用实例写进系统提示词。"""

    def __init__(self, *, parent_context, instances: list[dict[str, Any]]) -> None:
        super().__init__()
        self.parent_context = parent_context
        self.instances = {str(item["instance_id"]): item for item in instances}
        available = "\n".join(
            f"- @bot:{item['instance_id']}（{item.get('name') or item.get('bot_slug')}，"
            f"{item.get('bot_slug')}，{item.get('visibility')}）"
            for item in instances
        )
        self.system_prompt = (
            BOT_TASK_SYSTEM_PROMPT.format(available_bots=available) if instances else BOT_DRAFT_ONLY_SYSTEM_PROMPT
        )
        self.tools = self._build_tools()

    def wrap_model_call(
        self,
        request: ModelRequest[ContextT],
        handler: Callable[[ModelRequest[ContextT]], ModelResponse[ResponseT]],
    ) -> ModelResponse[ResponseT]:
        request = request.override(system_message=append_to_system_message(request.system_message, self.system_prompt))
        return handler(request)

    async def awrap_model_call(
        self,
        request: ModelRequest[ContextT],
        handler: Callable[[ModelRequest[ContextT]], Awaitable[ModelResponse[ResponseT]]],
    ) -> ModelResponse[ResponseT]:
        request = request.override(system_message=append_to_system_message(request.system_message, self.system_prompt))
        return await handler(request)

    def _uid(self) -> str:
        return str(getattr(self.parent_context, "uid", "") or "")

    def _parent_run_id(self) -> str | None:
        run_id = str(getattr(self.parent_context, "run_id", "") or "")
        return run_id or None

    def _build_tools(self) -> list[StructuredTool]:
        async def abot_start(
            instance_id: Annotated[str, "要派发的常驻 Bot 实例 ID，取系统提示词可用项里 @bot: 之后的部分。"],
            intent: Annotated[str, "交给 Bot 的任务说明，包含目标、上下文和期望输出。"],
            runtime: ToolRuntime,
            params: Annotated[dict | None, "可选的任务参数。"] = None,
        ) -> dict:
            from yuxi.services import bot_service

            if instance_id not in self.instances:
                return {"status": "error", "code": "bot_instance_not_found", "message": "该实例不在可派发范围内"}
            async with pg_manager.get_async_session_context() as db:
                user = await _load_user(db, self._uid())
                if user is None:
                    return {"status": "error", "code": "bot_forbidden", "message": "运行身份不存在"}
                try:
                    instance = await bot_service.get_instance(db, user=user, instance_id=instance_id)
                    item = await bot_service.dispatch(
                        db,
                        user=user,
                        instance=instance,
                        intent=intent,
                        request_id=_tool_request_id("botstart", getattr(runtime, "tool_call_id", instance_id)),
                        params=params,
                        parent_run_id=self._parent_run_id(),
                    )
                except Exception as exc:
                    code = getattr(exc, "code", None) or "bot_invalid_request"
                    return {"status": "error", "code": code, "message": str(exc)}
                return {
                    "status": "ok",
                    "instance_id": str(instance.id),
                    "item_id": str(item.id),
                    "run_id": item.run_id,
                    "thread_id": item.thread_id,
                    "item_status": item.status,
                    "start_failed": bool(item.start_error_code),
                    "error_code": item.start_error_code,
                    "item_url": f"/bots/{instance.id}/items/{item.id}",
                }

        async def abot_await(
            run_id: Annotated[str, "bot_start 返回的 run_id。"],
            timeout_seconds: Annotated[int, "最长等待秒数，范围 5 到 600。"] = 180,
        ) -> dict:
            from yuxi.services import bot_service

            deadline = time.monotonic() + min(max(int(timeout_seconds or 180), 5), 600)
            snapshot: dict[str, Any] = {}
            while True:
                async with pg_manager.get_async_session_context() as db:
                    user = await _load_user(db, self._uid())
                    if user is None:
                        return {"status": "error", "code": "bot_forbidden", "message": "运行身份不存在"}
                    try:
                        item, _run = await bot_service.get_item_for_run(db, user=user, run_id=run_id)
                        await bot_service.project_item(db, item=item)
                        serialized = bot_service.serialize_item(item, viewer_uid=str(user.uid))
                        snapshot = {
                            "status": "ok",
                            "run_id": str(run_id),
                            "item_id": str(item.id),
                            "instance_id": str(item.instance_id),
                            "item_status": item.status,
                            "summary": serialized["summary"],
                            "decision": serialized["decision"],
                            "closed_reason": item.closed_reason,
                            "item_url": f"/bots/{item.instance_id}/items/{item.id}",
                        }
                    except Exception as exc:
                        return {
                            "status": "error",
                            "code": getattr(exc, "code", "bot_run_not_found"),
                            "message": str(exc),
                        }
                if snapshot.get("item_status") in ("CLOSED", "NEEDS_YOU", "SUGGESTED"):
                    return snapshot
                if time.monotonic() >= deadline:
                    snapshot["timed_out"] = True
                    return snapshot
                await asyncio.sleep(1.0)

        async def abot_status(run_id: Annotated[str, "bot_start 返回的 run_id。"]) -> dict:
            from yuxi.services import bot_service

            async with pg_manager.get_async_session_context() as db:
                user = await _load_user(db, self._uid())
                if user is None:
                    return {"status": "error", "code": "bot_forbidden", "message": "运行身份不存在"}
                try:
                    item, run = await bot_service.get_item_for_run(db, user=user, run_id=run_id)
                    await bot_service.project_item(db, item=item)
                    events = await bot_service.list_item_events(
                        db,
                        user=user,
                        item_id=str(item.id),
                        limit=5,
                        tail=True,
                    )
                except Exception as exc:
                    return {"status": "error", "code": getattr(exc, "code", "bot_run_not_found"), "message": str(exc)}
                return {
                    "status": "ok",
                    "run_id": str(run_id),
                    "run_status": str(run.status),
                    "item_id": str(item.id),
                    "item_status": item.status,
                    "recent_events": [{"type": event["type"], "payload": event["payload"]} for event in events],
                }

        async def abot_cancel(
            run_id: Annotated[str, "bot_start 返回的 run_id。"],
            runtime: ToolRuntime,
        ) -> dict:
            from yuxi.services import bot_service

            async with pg_manager.get_async_session_context() as db:
                user = await _load_user(db, self._uid())
                if user is None:
                    return {"status": "error", "code": "bot_forbidden", "message": "运行身份不存在"}
                try:
                    result = await bot_service.cancel_run(
                        db,
                        user=user,
                        run_id=run_id,
                        request_id=_tool_request_id("botcancel", getattr(runtime, "tool_call_id", run_id)),
                    )
                except Exception as exc:
                    return {"status": "error", "code": getattr(exc, "code", "bot_run_not_found"), "message": str(exc)}
                return {"status": "ok", **result}

        async def abot_draft(
            name: Annotated[str, "Bot 名称。"],
            purpose: Annotated[str, "一句话职责，1 到 200 字。"],
            category: Annotated[str, "分类：patrol、review、data、research、admin 或 general。"] = "general",
            surfaces: Annotated[list[str] | None, "入口：dispatch 与 automation 的子集。"] = None,
            requires_tools: Annotated[list[str] | None, "工具档位列表。"] = None,
            memory_enabled: Annotated[bool | None, "是否使用实例级记忆。"] = None,
            visibility: Annotated[str | None, "可见性：personal、team 或 workspace；默认 personal。"] = None,
            template_slug: Annotated[str | None, "可选：从模板库的哪个模板派生。"] = None,
        ) -> dict:
            from yuxi.services import bot_draft_service

            async with pg_manager.get_async_session_context() as db:
                user = await _load_user(db, self._uid())
                if user is None:
                    return {"status": "error", "code": "bot_forbidden", "message": "运行身份不存在"}
                try:
                    capabilities = {"requires_tools": requires_tools} if requires_tools else None
                    draft = await bot_draft_service.create_draft(
                        user=user,
                        payload={
                            "name": name,
                            "purpose": purpose,
                            "category": category,
                            "surfaces": surfaces or ["dispatch"],
                            **({"capabilities": capabilities} if capabilities else {}),
                            "memory_enabled": memory_enabled,
                            **({"visibility": visibility} if visibility else {}),
                            **({"template_slug": template_slug} if template_slug else {}),
                        },
                        db=db,
                    )
                except Exception as exc:
                    return {
                        "status": "error",
                        "code": getattr(exc, "code", "bot_manifest_invalid"),
                        "message": str(exc),
                    }
                return {"status": "ok", "draft": draft}

        tools: list[StructuredTool] = []
        if self.instances:
            tools.extend(
                [
                    _async_only_tool(
                        name="bot_start",
                        coroutine=abot_start,
                        description="把一件需要独立完成或长期跟进的任务派发给常驻 Bot，立即返回 item_id 与 run_id。",
                    ),
                    _async_only_tool(
                        name="bot_await",
                        coroutine=abot_await,
                        description="等待一次 Bot 运行结束或等待决策，返回摘要与事项深链。",
                    ),
                    _async_only_tool(
                        name="bot_status",
                        coroutine=abot_status,
                        description="查询一次 Bot 运行的当前状态与最近事项事件。",
                    ),
                    _async_only_tool(
                        name="bot_cancel",
                        coroutine=abot_cancel,
                        description="取消一次 Bot 运行。",
                    ),
                ]
            )
        tools.append(
            _async_only_tool(
                name="bot_draft",
                coroutine=abot_draft,
                description="生成常驻 Bot 的创建草稿（不落库），供用户确认后再创建。",
            )
        )
        return tools
