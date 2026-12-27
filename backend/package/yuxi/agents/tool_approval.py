from pathlib import PurePosixPath
from typing import Literal

from langchain.agents.middleware import HumanInTheLoopMiddleware

ToolApprovalMode = Literal["default", "always_trust"]

DEFAULT_TOOL_APPROVAL_MODE: ToolApprovalMode = "default"
TOOL_APPROVAL_MODES = frozenset({"default", "always_trust"})
# 默认审批模式下需要拦截或对子 Agent 隐藏的敏感 backend 工具。
SENSITIVE_BACKEND_TOOLS = frozenset({"write_file", "edit_file", "execute"})
_ALLOWED_DECISIONS = ["approve", "reject"]


def normalize_tool_approval_mode(value: object) -> ToolApprovalMode:
    mode = value.strip() if isinstance(value, str) else value
    if mode not in TOOL_APPROVAL_MODES:
        raise ValueError(f"不支持的 tool_approval_mode: {value}")
    return mode


def create_tool_approval_middleware(
    mode: ToolApprovalMode,
    *,
    current_project_path: str | None = None,
    plane_bound: bool = False,
):
    """按审批模式与当前 Project 构造敏感工具审批。"""
    if mode == "always_trust":
        return None

    write_requires_approval = _project_write_requires_approval(current_project_path or "")
    interrupt_on = {
        "write_file": {"allowed_decisions": _ALLOWED_DECISIONS, "when": write_requires_approval},
        "edit_file": {"allowed_decisions": _ALLOWED_DECISIONS, "when": write_requires_approval},
        "execute": {"allowed_decisions": _ALLOWED_DECISIONS},
    }
    if plane_bound:
        from yuxi.services.plane_auth_service import plane_config
        from yuxi.services.plane_context_service import DATA_PROPOSAL_TOOL
        from yuxi.services.plane_mcp_client import PLANE_WEEKLY_REPORT_EXECUTE_TOOL, PLANE_WRITE_TOOL_NAMES

        interrupt_on[PLANE_WEEKLY_REPORT_EXECUTE_TOOL] = {"allowed_decisions": _ALLOWED_DECISIONS}

        if getattr(plane_config, "plane_write_tools_enabled", False):
            # Data Agent 的提案只创建不可变提案、不改业务数据：确认在提案卡上完成，
            # 不再为同一次修改弹两遍确认。
            proposal_on_card = getattr(plane_config, "plane_data_agent_enabled", False)
            for name in sorted(PLANE_WRITE_TOOL_NAMES):
                if proposal_on_card and name == DATA_PROPOSAL_TOOL:
                    continue
                interrupt_on[name] = {"allowed_decisions": _ALLOWED_DECISIONS}
        if getattr(plane_config, "plane_artifact_delivery_enabled", False):
            interrupt_on["present_artifacts"] = {"allowed_decisions": _ALLOWED_DECISIONS}
    return HumanInTheLoopMiddleware(interrupt_on=interrupt_on)


def _project_write_requires_approval(current_project_path: str):
    """创建仅豁免当前 Project 写入的审批谓词。"""
    project_root = _normalize_runtime_path(current_project_path)

    def requires_approval(request) -> bool:
        """非法路径或 Project 外路径继续请求人工确认。"""
        args = request.tool_call.get("args")
        file_path = _normalize_runtime_path(args.get("file_path") if isinstance(args, dict) else None)
        if project_root is None or file_path is None:
            return True
        return file_path != project_root and project_root not in file_path.parents

    return requires_approval


def _normalize_runtime_path(value: object) -> PurePosixPath | None:
    """将审批参数收敛为无跳转的 Sandbox 绝对路径。"""
    if not isinstance(value, str):
        return None
    raw = value.strip()
    path = PurePosixPath(raw)
    if not raw or not path.is_absolute() or ".." in path.parts or "\\" in raw or "://" in raw:
        return None
    return path
