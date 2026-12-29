from __future__ import annotations

from dataclasses import dataclass

from deepagents.backends import CompositeBackend
from deepagents.middleware.filesystem import (
    NUM_CHARS_PER_TOKEN,
    TOOLS_EXCLUDED_FROM_EVICTION,
    FilesystemMiddleware,
    FsToolName,
)
from langchain_core.messages import ToolMessage

from yuxi.agents.backends.paths import runtime_workdir_path, tool_result_filename
from yuxi.agents.backends.tool_result_eviction import (
    LARGE_TOOL_RESULT_MESSAGE,
    build_evicted_content,
    build_evicted_tool_message,
    create_content_preview,
    extract_text_from_message,
)
from yuxi.services.skills.projection import refresh_user_skill_projection_async

from .sandbox import ProvisionerSandboxBackend

# Yuxi 在 DeepAgents 内建排除集之上额外豁免自带分页语义的工具结果，
# 避免 read_file/offload 循环与 read_tool_result 的递归淘汰。
_TOOL_RESULT_EVICTION_EXEMPT_TOOLS = frozenset(TOOLS_EXCLUDED_FROM_EVICTION) | {
    "open_kb_document",
    "read_tool_result",
}

# 文件工具 allowlist：显式排除 destructive delete。Yuxi backend 未实现 delete，
# 且删除语义需要审批与审计设计，开放前不应让模型看到该工具。
_AGENT_FS_TOOLS: tuple[FsToolName, ...] = (
    "ls",
    "read_file",
    "write_file",
    "edit_file",
    "glob",
    "grep",
    "execute",
)


class YuxiFilesystemMiddleware(FilesystemMiddleware):
    """Filesystem middleware that budgets large tool outputs before they hit model context.

    大结果落盘文件名使用 `<工具名>--<tool_call_id>.<json|txt>`，让用户在对话目录中
    看懂每个文件来自哪个工具；模型收到的读取路径与落盘路径保持一致。
    """

    def wrap_tool_call(self, request, handler):
        tool_result = handler(request)

        if request.tool_call["name"] in _TOOL_RESULT_EVICTION_EXEMPT_TOOLS:
            return tool_result
        if self._tool_token_limit_before_evict is None:
            return tool_result

        return self._intercept_large_tool_result(tool_result)

    async def awrap_tool_call(self, request, handler):
        tool_result = await handler(request)

        if request.tool_call["name"] in _TOOL_RESULT_EVICTION_EXEMPT_TOOLS:
            return tool_result
        if self._tool_token_limit_before_evict is None:
            return tool_result

        return await self._aintercept_large_tool_result(tool_result)

    def _resolve_capture(self, resolved_backend, tool_call_id):
        """execute 源头捕获沿用上游的后端路由判定，只把捕获文件名改为可读命名。"""
        capture = super()._resolve_capture(resolved_backend, tool_call_id)
        if capture is None:
            return None
        executor, _capture_path = capture
        return executor, f"{self._large_tool_results_prefix}/{tool_result_filename('execute', tool_call_id, '')}"

    def _process_large_message(self, message: ToolMessage, resolved_backend):
        """同步淘汰：阈值判定与上游一致，落盘文件名改为可读命名。"""
        if not self._tool_token_limit_before_evict:
            return message, False
        content = extract_text_from_message(message)
        if len(content) <= NUM_CHARS_PER_TOKEN * self._tool_token_limit_before_evict:
            return message, False
        file_path = self._tool_result_path(message, content)
        result = resolved_backend.write(file_path, content)
        if result is None or result.error:
            return message, False
        return self._build_evicted_message(message, file_path, content), True

    async def _aprocess_large_message(self, message: ToolMessage, resolved_backend):
        """异步淘汰：与同步路径同一命名规则。"""
        if not self._tool_token_limit_before_evict:
            return message, False
        content = extract_text_from_message(message)
        if len(content) <= NUM_CHARS_PER_TOKEN * self._tool_token_limit_before_evict:
            return message, False
        file_path = self._tool_result_path(message, content)
        result = await resolved_backend.awrite(file_path, content)
        if result is None or result.error:
            return message, False
        return self._build_evicted_message(message, file_path, content), True

    def _tool_result_path(self, message: ToolMessage, content: str) -> str:
        """返回当前 Workdir 下该工具结果的可读落盘路径。"""
        return f"{self._large_tool_results_prefix}/{tool_result_filename(message.name, message.tool_call_id, content)}"

    @staticmethod
    def _build_evicted_message(message: ToolMessage, file_path: str, content: str) -> ToolMessage:
        """返回首尾预览、续读引用与原始消息身份字段。"""
        result_ref = file_path.rsplit("/", 1)[-1]
        replacement_text = LARGE_TOOL_RESULT_MESSAGE.format(
            tool_call_id=message.tool_call_id,
            file_path=file_path,
            result_ref=result_ref,
            content_sample=create_content_preview(content),
        )
        evicted = build_evicted_tool_message(message, build_evicted_content(message, replacement_text))
        return evicted.model_copy(
            update={
                "additional_kwargs": {
                    **dict(evicted.additional_kwargs),
                    "tool_result_eviction": {"result_ref": result_ref},
                }
            }
        )


@dataclass(frozen=True)
class _BackendScope:
    runtime_scope_id: str
    workdir_relative_path: str
    uid: str

    @property
    def workdir_path(self) -> str:
        return runtime_workdir_path(self.workdir_relative_path)

    @classmethod
    def from_sources(cls, *sources, error_context: str) -> _BackendScope:
        def string_value(key: str) -> str | None:
            for source in sources:
                value = source.get(key) if isinstance(source, dict) else getattr(source, key, None)
                if isinstance(value, str) and value.strip():
                    return value.strip()
            return None

        thread_id = string_value("thread_id")
        if not thread_id:
            raise ValueError(f"thread_id is required in {error_context}")

        uid = string_value("uid")
        if not uid:
            raise ValueError(f"uid is required in {error_context}")

        runtime_scope_id = string_value("runtime_scope_id") or thread_id
        relative_path = string_value("workdir_relative_path") or ""
        return cls(
            runtime_scope_id=runtime_scope_id,
            workdir_relative_path=relative_path,
            uid=uid,
        )

    def create_backend(self) -> CompositeBackend:
        if not self.workdir_relative_path:
            raise ValueError("workdir path is required in runtime context")
        # artifacts_root 指向 outputs 目录：Filesystem/Summarization middleware 由此
        # 派生 large_tool_results 与 conversation_history 前缀，与 Yuxi 契约一致。
        return CompositeBackend(
            default=ProvisionerSandboxBackend(
                thread_id=self.runtime_scope_id,
                uid=self.uid,
                workdir_path=self.workdir_relative_path,
                create_if_missing=True,
            ),
            routes={},
            artifacts_root=f"{self.workdir_path.rstrip('/')}/outputs",
        )


async def sync_agent_context_skills(context) -> None:
    """在 Agent Run 初始化时同步当前用户获授权的共享 Skill 投影。"""
    scope = _BackendScope.from_sources(context, error_context="runtime context")
    await refresh_user_skill_projection_async(scope.uid)


def create_agent_composite_backend(context) -> CompositeBackend:
    """按已准备的 Agent context 构造本 Run 独享的 CompositeBackend 实例。

    DeepAgents 0.7 移除了 backend factory：每次 graph 构造时基于 context 创建
    具体实例，并由 filesystem 与 summary middleware 共用同一实例，保持
    user/thread/file_thread 的隔离边界。
    """
    return _BackendScope.from_sources(context, error_context="agent context").create_backend()


def create_agent_filesystem_middleware(
    tool_token_limit_before_evict: int | None = None,
    *,
    backend: CompositeBackend,
    disabled_tools: frozenset[str] = frozenset(),
) -> FilesystemMiddleware:
    """构造文件系统中间件，在 ToolNode 注册前排除禁用工具。"""
    return YuxiFilesystemMiddleware(
        backend=backend,
        tool_token_limit_before_evict=tool_token_limit_before_evict,
        tools=[name for name in _AGENT_FS_TOOLS if name not in disabled_tools],
    )
