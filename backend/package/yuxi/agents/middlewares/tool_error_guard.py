from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
from collections.abc import Awaitable, Callable
from typing import Any

from langchain.agents.middleware.types import (
    AgentMiddleware,
    ToolCallRequest,
)
from langchain_core.messages import ToolMessage
from langgraph.errors import GraphBubbleUp

logger = logging.getLogger(__name__)

_RETHROW_EXCEPTIONS = (GraphBubbleUp, asyncio.CancelledError, KeyboardInterrupt, SystemExit)

_ERROR_HINT = (
    "请分析报错原因后继续：参数问题请修正后重试；该工具不支持当前输入"
    "（如路径域不匹配、文件不可达）时改用其它合适的工具或方法；"
    "同一调用连续两次同因失败后停止重试，如实向用户说明情况。"
)

_BLOCKED_HINT = (
    "相同调用已在本任务中按同类原因连续失败两次，本次不再执行。"
    "请修正输入、改用其他工具或方法，或基于已有结果说明缺口，不要继续重复同一调用。"
)


class ToolErrorGuardMiddleware(AgentMiddleware):
    """隔离工具异常，并阻止同一 Run 内同因失败调用无限重试。"""

    def wrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], Any],
    ) -> Any:
        blocked = self._blocked_tool_message(request)
        if blocked is not None:
            return blocked
        try:
            result = handler(request)
        except _RETHROW_EXCEPTIONS:
            raise
        except Exception as exc:
            return self._error_tool_message(request, exc)
        return self._mark_error_result(request, result)

    async def awrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], Awaitable[Any]],
    ) -> Any:
        blocked = self._blocked_tool_message(request)
        if blocked is not None:
            return blocked
        try:
            result = await handler(request)
        except _RETHROW_EXCEPTIONS:
            raise
        except Exception as exc:
            return self._error_tool_message(request, exc)
        return self._mark_error_result(request, result)

    def _blocked_tool_message(self, request: ToolCallRequest) -> ToolMessage | None:
        """同 Run 同调用同因失败两次后，在第三次调用前直接拦截。"""
        identity = self._call_identity(request)
        if identity is None:
            return None
        failures = self._previous_failures(request, identity)
        if len(failures) < 2 or failures[-1] != failures[-2]:
            return None
        tool_call = request.tool_call or {}
        name = str(tool_call.get("name") or "unknown")
        return ToolMessage(
            content=f"工具 {name} 停止重试：{_BLOCKED_HINT}",
            name=name,
            tool_call_id=str(tool_call.get("id") or ""),
            status="error",
            additional_kwargs={
                "tool_error_guard": {
                    **identity,
                    "failure_kind": failures[-1],
                    "blocked": True,
                }
            },
        )

    def _mark_error_result(self, request: ToolCallRequest, result: Any) -> Any:
        """为工具层直接返回的错误消息补上可比较的失败指纹。"""
        if not isinstance(result, ToolMessage) or result.status != "error":
            return result
        guard = result.additional_kwargs.get("tool_error_guard")
        if isinstance(guard, dict):
            return result
        identity = self._call_identity(request)
        if identity is None:
            return result
        failure_kind = self._failure_kind_from_content(str(result.content or ""))
        additional_kwargs = {
            **dict(result.additional_kwargs),
            "tool_error_guard": {**identity, "failure_kind": failure_kind},
        }
        return result.model_copy(update={"additional_kwargs": additional_kwargs})

    @staticmethod
    def _error_tool_message(request: ToolCallRequest, exc: Exception) -> ToolMessage:
        tool_call = request.tool_call or {}
        name = str(tool_call.get("name") or "unknown")
        tool_call_id = str(tool_call.get("id") or "")
        # 工具异常文本可能包含凭据或私有路径，不能进入模型上下文或日志。
        error_type = type(exc).__name__
        logger.warning("[tool-error-guard] 工具 %s 执行异常：%s", name, error_type)
        content = f"工具 {name} 执行失败：{error_type}\n{_ERROR_HINT}"
        identity = ToolErrorGuardMiddleware._call_identity(request)
        additional_kwargs = (
            {"tool_error_guard": {**identity, "failure_kind": error_type}} if identity is not None else {}
        )
        return ToolMessage(
            content=content,
            name=name,
            tool_call_id=tool_call_id,
            status="error",
            additional_kwargs=additional_kwargs,
        )

    @staticmethod
    def _call_identity(request: ToolCallRequest) -> dict[str, str] | None:
        """生成不含原始参数的调用指纹和任务作用域。"""
        tool_call = request.tool_call or {}
        name = str(tool_call.get("name") or "").strip()
        if not name:
            return None
        args = tool_call.get("args")
        try:
            canonical_args = json.dumps(args, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
        except Exception:  # noqa: BLE001 - 无法规范化的外部对象按类型降级，不阻断工具本体校验
            canonical_args = type(args).__name__
        signature = hashlib.sha256(f"{name}\0{canonical_args}".encode()).hexdigest()
        context = getattr(getattr(request, "runtime", None), "context", None)
        run_id = getattr(context, "run_id", None)
        if isinstance(run_id, str) and run_id.strip():
            scope = f"run:{run_id.strip()}"
        else:
            messages = ToolErrorGuardMiddleware._state_messages(request)
            last_human = max(
                (index for index, message in enumerate(messages) if getattr(message, "type", "") == "human"),
                default=-1,
            )
            scope = f"turn:{last_human}"
        return {"signature": signature, "scope": scope}

    @staticmethod
    def _previous_failures(request: ToolCallRequest, identity: dict[str, str]) -> list[str]:
        """读取同一作用域内当前调用在最近一次成功后的失败类别。"""
        messages = ToolErrorGuardMiddleware._state_messages(request)
        if identity["scope"].startswith("turn:"):
            last_human = max(
                (index for index, message in enumerate(messages) if getattr(message, "type", "") == "human"),
                default=-1,
            )
            messages = messages[last_human + 1 :]

        tool_call_signatures: dict[str, str] = {}
        for message in messages:
            for tool_call in getattr(message, "tool_calls", None) or []:
                call_id = str(tool_call.get("id") or "")
                if not call_id:
                    continue
                name = str(tool_call.get("name") or "")
                args = tool_call.get("args")
                try:
                    canonical_args = json.dumps(
                        args,
                        ensure_ascii=False,
                        sort_keys=True,
                        separators=(",", ":"),
                        default=str,
                    )
                except Exception:  # noqa: BLE001
                    canonical_args = type(args).__name__
                tool_call_signatures[call_id] = hashlib.sha256(f"{name}\0{canonical_args}".encode()).hexdigest()

        failures: list[str] = []
        for message in messages:
            if not isinstance(message, ToolMessage):
                continue
            call_signature = tool_call_signatures.get(str(message.tool_call_id or ""))
            if message.status != "error" and call_signature == identity["signature"]:
                failures = []
                continue
            guard = message.additional_kwargs.get("tool_error_guard")
            if (
                isinstance(guard, dict)
                and guard.get("scope") == identity["scope"]
                and guard.get("signature") == identity["signature"]
                and not guard.get("blocked")
                and isinstance(guard.get("failure_kind"), str)
            ):
                failures.append(guard["failure_kind"])
        return failures

    @staticmethod
    def _state_messages(request: ToolCallRequest) -> list[Any]:
        """读取当前图状态消息，供调用级熔断判断使用。"""
        state = getattr(request, "state", None)
        messages = state.get("messages") if isinstance(state, dict) else getattr(state, "messages", None)
        if messages is None:
            runtime = getattr(request, "runtime", None)
            runtime_state = getattr(runtime, "state", None)
            if isinstance(runtime_state, dict):
                messages = runtime_state.get("messages")
        return list(messages or [])

    @staticmethod
    def _failure_kind_from_content(content: str) -> str:
        """把工具错误文本归一化为不泄露原文的稳定类别。"""
        text = str(content or "").strip()
        first_line = " ".join(text.splitlines()[0].split()) if text else ""
        if not first_line:
            return "tool_error"
        normalized = re.sub(r"\b[0-9a-f]{8,}\b", "<id>", first_line.lower())
        normalized = re.sub(r"\d+", "<n>", normalized)
        return "sha:" + hashlib.sha256(normalized[:300].encode("utf-8")).hexdigest()[:16]
