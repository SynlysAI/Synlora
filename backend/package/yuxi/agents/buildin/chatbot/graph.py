from urllib.parse import quote

from deepagents.middleware.patch_tool_calls import PatchToolCallsMiddleware
from langchain.agents import create_agent
from langchain.agents.middleware import TodoListMiddleware

from yuxi.agents import BaseAgent
from yuxi.agents.backends import (
    create_agent_composite_backend,
    create_agent_filesystem_middleware,
    sync_agent_context_skills,
)
from yuxi.agents.backends.paths import runtime_workdir_path
from yuxi.agents.context import (
    DEFAULT_TOOL_RESULT_EVICTION_K_TOKENS,
)
from yuxi.agents.middlewares import (
    ImageInputCompatibilityMiddleware,
    NetworkRetryMiddleware,
    SteerMiddleware,
    TokenUsageMiddleware,
    ToolErrorGuardMiddleware,
    create_memory_middleware,
    create_summary_middleware_from_context,
)
from yuxi.agents.middlewares.bot_memory import create_bot_memory_middleware
from yuxi.agents.middlewares.bot_task import create_bot_task_middleware
from yuxi.agents.middlewares.skills import SkillsMiddleware
from yuxi.agents.middlewares.subagent_task import create_subagent_task_middleware
from yuxi.agents.tool_approval import (
    StrictToolAllowlistMiddleware,
    create_tool_approval_middleware,
    create_weekly_report_tool_approval_middleware,
    normalize_tool_approval_mode,
)
from yuxi.agents.toolkits.service import get_tool_instances_by_category, resolve_configured_runtime_tools
from yuxi.models.chat import load_chat_model, resolve_chat_model_spec
from yuxi.services.bot_config import UNATTENDED_RUN_KINDS
from yuxi.services.bot_collaboration_tools import build_capability_tools
from yuxi.services.plane_context_service import is_schedule_surface, system_automation_context

from .context import ChatBotContext
from .prompt import TODO_MID_PROMPT, build_prompt_with_context
from .state import ChatBotState

WEEKLY_REPORT_SUPPORT_TOOL_NAMES = ("ask_user_question",)
WEEKLY_REPORT_GENERIC_REPORT_CAPABILITIES = frozenset({"plane.report.save_draft", "plane.report.submit"})
WEEKLY_REPORT_LEGACY_WRITE_TOOL_NAMES = frozenset(
    {
        "prepare_weekly_report_operation",
        "execute_weekly_report_operation",
        "get_weekly_report_operation",
    }
)


def _weekly_report_expected_url(plane_runtime: dict | None) -> str:
    """从签名研究上下文推导本周报工作区的 MCP 地址，供工具执行前核对。"""
    research = (plane_runtime or {}).get("research_context")
    if not isinstance(research, dict):
        return ""
    issuer = str(research.get("issuer") or "").strip().rstrip("/")
    target = research.get("target") if isinstance(research.get("target"), dict) else {}
    slug = str(target.get("workspace_slug") or "").strip()
    if not issuer or not slug:
        return ""
    return f"{issuer}/api/research/workspaces/{quote(slug, safe='')}/weekly-report-agent/mcp/"


def _build_weekly_report_middlewares(context, *, allowed_tool_names: set[str]):
    """周报运行只挂必要治理中间件，不注入文件、技能或通用工具。"""
    return [
        ToolErrorGuardMiddleware(),
        StrictToolAllowlistMiddleware(allowed_tool_names),
        PatchToolCallsMiddleware(),
        NetworkRetryMiddleware(max_retries=getattr(context, "model_retry_times", 2)),
        TokenUsageMiddleware(),
        create_weekly_report_tool_approval_middleware(),
    ]


def _build_weekly_report_support_tools():
    """返回周报交互与确认所需的受控内置工具。"""
    buildin_tools = {tool.name: tool for tool in get_tool_instances_by_category("buildin")}
    missing = [name for name in WEEKLY_REPORT_SUPPORT_TOOL_NAMES if name not in buildin_tools]
    if missing:
        raise ValueError(f"周报运行缺少受控工具: {', '.join(missing)}")
    return [buildin_tools[name] for name in WEEKLY_REPORT_SUPPORT_TOOL_NAMES]


async def _build_weekly_report_runtime_tools(context, weekly_report: dict):
    """组装周报固定工具面；通用后端和用户配置工具不参与。"""
    from yuxi.services.plane_mcp_client import build_plane_weekly_report_tools

    weekly_tools = await build_plane_weekly_report_tools(
        context.thread_id,
        weekly_report,
        expected_url=_weekly_report_expected_url(getattr(context, "plane_runtime", None)),
    )
    tools = [*_build_weekly_report_support_tools(), *weekly_tools]
    names = [str(tool.name) for tool in tools]
    if len(names) != len(set(names)):
        raise ValueError("周报工具面存在重复工具名")
    return tools


async def _build_middlewares(context, backend, *, bot_run: bool = False):
    """构建中间件列表"""
    middlewares = [
        # 最外层隔离普通工具异常，保留取消与 interrupt 的传播。
        ToolErrorGuardMiddleware(),
        SteerMiddleware(),
        create_agent_filesystem_middleware(
            getattr(context, "tool_token_limit", DEFAULT_TOOL_RESULT_EVICTION_K_TOKENS) * 1024,
            backend=backend,
        ),
        SkillsMiddleware(),
    ]
    if bot_run:
        # Bot 运行注入实例记忆（作为数据），不注入用户级 Memory，也不挂派发工具。
        bot_memory = await create_bot_memory_middleware(context)
        if bot_memory:
            middlewares.append(bot_memory)
    else:
        memory_middleware = await create_memory_middleware(context)
        if memory_middleware:
            middlewares.append(memory_middleware)
        bot_task_middleware = await create_bot_task_middleware(context)
        if bot_task_middleware:
            middlewares.append(bot_task_middleware)
    subagent_middleware = await create_subagent_task_middleware(context)
    if subagent_middleware:
        middlewares.append(subagent_middleware)
    middlewares.extend(
        [
            create_summary_middleware_from_context(context, backend=backend),
            TodoListMiddleware(system_prompt=TODO_MID_PROMPT),
            PatchToolCallsMiddleware(),
            # 网络类错误(断网/连接抖动)按预算(默认600s)持续重试，非网络错误按 max_retries
            # 次数重试——两者合并进 NetworkRetryMiddleware，避免拆成两个中间件后因装配顺序
            # 或外层重试网络错误而放大预算。
            NetworkRetryMiddleware(
                max_retries=getattr(context, "model_retry_times", 2),
            ),
            ImageInputCompatibilityMiddleware(),
            TokenUsageMiddleware(),
        ]
    )
    approval_mode = normalize_tool_approval_mode(getattr(context, "tool_approval_mode", "default"))
    plane_runtime = getattr(context, "plane_runtime", None) or {}
    collaboration_runtime = getattr(context, "bot_collaboration", None)
    if plane_runtime.get("weekly_report") and not isinstance(collaboration_runtime, dict):
        if bot_run:
            raise ValueError("周报运行必须使用封闭装配")
        approval_mode = "default"
    approval_middleware = create_tool_approval_middleware(
        approval_mode,
        current_project_path=runtime_workdir_path(context.workdir_relative_path),
        plane_bound=bool(plane_runtime.get("plane_mcp") or plane_runtime.get("weekly_report")),
    )
    if approval_middleware:
        middlewares.append(approval_middleware)
    elif isinstance(collaboration_runtime, dict) and plane_runtime.get("weekly_report"):
        middlewares.append(create_weekly_report_tool_approval_middleware())
    return middlewares


class ChatbotAgent(BaseAgent):
    name = "智能助手"
    description = "基础的对话机器人，可以回答问题，可在配置中启用需要的工具。"
    capabilities = ["file_upload", "files", "context_compression"]
    context_schema = ChatBotContext

    async def get_graph(self, *, context, **kwargs):
        """从显式准备的 Context 构建执行图。"""
        if not getattr(context, "_runtime_prepared", False):
            raise ValueError("构图需要已准备的 Context")
        model_spec = resolve_chat_model_spec(context.model)
        plane_runtime = getattr(context, "plane_runtime", None)
        bot_runtime = getattr(context, "bot_runtime", None)
        bot_kind = str((bot_runtime or {}).get("kind") or "")
        if (system_context := system_automation_context(plane_runtime)) is not None:
            from yuxi.services.plane_mcp_client import build_plane_runtime_tools

            mcp = plane_runtime.get("plane_mcp")
            tools = (
                await build_plane_runtime_tools(context.thread_id, mcp, system_context=system_context) if mcp else []
            )
            # 通用中间件会自行注入文件、记忆、待办等工具，不进入系统判定图。
            middlewares = [PatchToolCallsMiddleware(), NetworkRetryMiddleware(), TokenUsageMiddleware()]
        elif is_schedule_surface(plane_runtime):
            # Dock 定时计划的一次运行：无人值守，只装配 Plane 注入的只读工具（本地工具为零），
            # 不带文件、记忆、待办、子智能体等通用中间件。装配与系统判定图同一条边界，
            # 工具面按会话 grant 的 allowed_tools 过滤。
            tools = await resolve_configured_runtime_tools(context, unattended=True)
            middlewares = [PatchToolCallsMiddleware(), NetworkRetryMiddleware(), TokenUsageMiddleware()]
        elif bot_runtime and bot_kind in UNATTENDED_RUN_KINDS:
            # Bot 无值守运行：只装配 Plane 注入的只读工具；记忆整理不装配任何工具。
            tools = (
                [] if bot_kind == "memory_upkeep" else await resolve_configured_runtime_tools(context, unattended=True)
            )
            middlewares = [PatchToolCallsMiddleware(), NetworkRetryMiddleware(), TokenUsageMiddleware()]
            if bot_kind != "memory_upkeep":
                # 记忆整理的输入正文已带当前记忆；其余无值守运行按数据注入实例记忆。
                bot_memory = await create_bot_memory_middleware(context)
                if bot_memory:
                    middlewares.append(bot_memory)
        elif bot_runtime:
            collaboration = getattr(context, "bot_collaboration", None)
            weekly_report = plane_runtime.get("weekly_report") if isinstance(plane_runtime, dict) else None
            if isinstance(collaboration, dict):
                # 协作运行只装配精确能力；周报未迁移的读取/变更和旧兼容路径按契约按需保留。
                await sync_agent_context_skills(context)
                backend = create_agent_composite_backend(context)
                tools = await resolve_configured_runtime_tools(context, include_plane_mcp=False)
                capability_tools = build_capability_tools(context, collaboration)
                extra_tools = []
                if isinstance(weekly_report, dict):
                    from yuxi.services.plane_mcp_client import build_plane_weekly_report_tools

                    weekly_tools = await build_plane_weekly_report_tools(
                        context.thread_id,
                        weekly_report,
                        expected_url=_weekly_report_expected_url(plane_runtime),
                    )
                    capability_ids = {
                        str(item.get("capability_id") or "")
                        for item in collaboration.get("capability_descriptors") or []
                        if isinstance(item, dict)
                    }
                    if capability_ids & WEEKLY_REPORT_GENERIC_REPORT_CAPABILITIES:
                        weekly_tools = [
                            tool for tool in weekly_tools if str(tool.name) not in WEEKLY_REPORT_LEGACY_WRITE_TOOL_NAMES
                        ]
                    existing_names = {str(tool.name) for tool in tools}
                    support_tools = [
                        tool for tool in _build_weekly_report_support_tools() if str(tool.name) not in existing_names
                    ]
                    extra_tools.extend([*support_tools, *weekly_tools])
                extra_tools.extend(capability_tools)
                existing_names = {str(tool.name) for tool in tools}
                extra_names = [str(tool.name) for tool in extra_tools]
                if len(extra_names) != len(set(extra_names)) or existing_names & set(extra_names):
                    raise ValueError("协作能力工具名与已配置工具冲突")
                tools = [*tools, *extra_tools]
                middlewares = await _build_middlewares(context, backend, bot_run=True)
            elif isinstance(weekly_report, dict):
                tools = await _build_weekly_report_runtime_tools(context, weekly_report)
                middlewares = _build_weekly_report_middlewares(
                    context,
                    allowed_tool_names={str(tool.name) for tool in tools},
                )
            else:
                # Bot 派发类运行：可提问、可审批、可交付；不挂 bot_task，避免递归派发。
                await sync_agent_context_skills(context)
                backend = create_agent_composite_backend(context)
                tools = await resolve_configured_runtime_tools(context)
                middlewares = await _build_middlewares(context, backend, bot_run=True)
        else:
            await sync_agent_context_skills(context)
            backend = create_agent_composite_backend(context)
            tools = await resolve_configured_runtime_tools(context)
            weekly_report = plane_runtime.get("weekly_report") if isinstance(plane_runtime, dict) else None
            if isinstance(weekly_report, dict):
                from yuxi.services.plane_mcp_client import build_plane_weekly_report_tools

                weekly_tools = await build_plane_weekly_report_tools(
                    context.thread_id,
                    weekly_report,
                    expected_url=_weekly_report_expected_url(plane_runtime),
                )
                existing_names = {str(tool.name) for tool in tools}
                if existing_names & {str(tool.name) for tool in weekly_tools}:
                    raise ValueError("周报 MCP 工具名与已配置工具冲突")
                tools = [*tools, *weekly_tools]
            if getattr(context, "plane_reference_tools", False):
                from yuxi.services.plane_data_reference_service import build_plane_reference_tools

                tools = [*tools, *build_plane_reference_tools(context.uid)]
            middlewares = await _build_middlewares(context, backend)
        graph = create_agent(
            model=load_chat_model(
                fully_specified_name=model_spec,
                session_id=context.thread_id,
                uid=context.uid,
            ),
            tools=tools,
            system_prompt=build_prompt_with_context(context),
            middleware=middlewares,
            state_schema=ChatBotState,
            checkpointer=await self._get_checkpointer(),
        )
        return graph


def main():
    pass


if __name__ == "__main__":
    main()
    # asyncio.run(main())
