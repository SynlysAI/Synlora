from types import SimpleNamespace

from yuxi.agents.buildin.chatbot.prompt import (
    PROMPT,
    _bot_dispatch_rules,
    _bot_unattended_rules,
    build_prompt_with_context,
)


def test_bot_run_rules_scope_the_optional_report_body():
    """正文通道只对人工派发的 findings 开放；无值守 findings 不写正文，report 分支仍按契约写。"""
    dispatch = _bot_dispatch_rules()
    assert "结果种类为 findings 时" in dispatch
    assert "report.markdown" in dispatch
    unattended = _bot_unattended_rules("automation")
    assert "结果种类为 findings 时不写 report 正文" in unattended
    assert "声明为 report 的分支仍按契约写 report.markdown" in unattended


def test_unattended_bot_run_prompt_forbids_findings_body_only():
    """无值守运行渲染真实提示词：禁止 findings 正文，但不误伤声明为 report 的分支。"""
    prompt = build_prompt_with_context(
        SimpleNamespace(
            workdir_path="/home/gem/user-data/projects/11111111-1111-4111-8111-111111111111",
            system_prompt="巡检人设",
            bot_runtime={"kind": "automation"},
        )
    )

    assert "巡检人设" in prompt
    assert "结果种类为 findings 时不写 report 正文" in prompt
    assert "可以额外写 report.markdown" not in prompt


def test_schedule_surface_prompt_has_no_body_permission():
    """定时计划不渲染派发规则：正文许可不会出现在严格读取方的运行里。"""
    prompt = build_prompt_with_context(
        SimpleNamespace(
            workdir_path="/home/gem/user-data/projects/11111111-1111-4111-8111-111111111111",
            system_prompt="巡检人设",
            plane_runtime={"surface": "schedule"},
        )
    )

    assert "巡检人设" in prompt
    assert "可以额外写 report.markdown" not in prompt


def test_chatbot_prompt_prefers_complete_explanatory_paragraphs():
    assert "减少 bullet points" in PROMPT
    assert "完整的句子和段落" in PROMPT
    assert "详细的解释和背景信息" in PROMPT


def test_chatbot_prompt_declares_workspace_visibility_and_default_write_boundary():
    prompt = build_prompt_with_context(
        SimpleNamespace(
            workdir_path="/home/gem/user-data/projects/11111111-1111-4111-8111-111111111111",
            system_prompt="",
        )
    )

    assert "可以读取其他 Project 目录作为参考" in prompt
    assert "未经用户明确要求，不得在当前 Project Workdir 之外" in prompt
    assert "/home/gem/user-data/agents/skills/" in prompt
    assert "html:preview" not in prompt


def test_chatbot_prompt_keeps_plane_runs_inside_current_workdir():
    """Plane 会话不引导读取其他 Project 或 Workdir 之外的历史文件，页面文件经 Plane 工具按需读取。"""
    prompt = build_prompt_with_context(
        SimpleNamespace(
            workdir_path="/home/gem/user-data/projects/11111111-1111-4111-8111-111111111111",
            system_prompt="",
            plane_runtime={"plane_mcp": {"url": "http://plane.test/api/mcp/"}},
        )
    )

    assert "可以读取其他 Project 目录作为参考" not in prompt
    assert "本会话只使用当前 Project Workdir" in prompt
    assert "通过 Plane 工具按需读取" in prompt
    assert "未经用户明确要求，不得在当前 Project Workdir 之外" in prompt


def _plane_runtime(scope_kind: str) -> dict:
    return {
        "plane_mcp": {"url": "http://plane.test/api/research/workspaces/ws/agent-access/mcp/"},
        "research_context": {
            "schema_version": "agent-context.v3",
            "subject": {"scope_kind": scope_kind, "plane_user_id": "1"},
            "target": {"type": "RESEARCH_CHAIN_STAGE", "workspace_slug": "ws"},
            "policy": {"allowed_tools": ["get_research_automation_stage_facts"]},
            "manifest": {"summary": "automation research_alert.action_match run x"},
        },
    }


def test_system_automation_prompt_only_keeps_persona_and_signed_context():
    """系统判定没有文件、交付与写工具：提示词不得描述它并不具备的能力。"""
    prompt = build_prompt_with_context(
        SimpleNamespace(
            workdir_path="/home/gem/user-data/projects/11111111-1111-4111-8111-111111111111",
            system_prompt="你是 Plane 科研链预警的自动判定员",
            plane_runtime=_plane_runtime("SYSTEM_AUTOMATION"),
        )
    )

    assert prompt.startswith("当前日期：")
    assert "你是 Plane 科研链预警的自动判定员" in prompt
    assert "目标：RESEARCH_CHAIN_STAGE / workspace=ws" in prompt
    assert "允许工具：get_research_automation_stage_facts" in prompt
    assert "交互式智能体" not in prompt
    assert "文件系统约束" not in prompt
    assert "outputs/" not in prompt
    assert "Context summary" not in prompt
    assert "Delivery & write rules" not in prompt
    assert "present_artifacts" not in prompt
    assert "plane_prepare_research_operation" not in prompt


def test_interactive_plane_session_keeps_delivery_and_write_rules():
    """收敛只针对系统判定；交互式 Plane 会话仍带摘要与交付 / 写规则。"""
    prompt = build_prompt_with_context(
        SimpleNamespace(
            workdir_path="/home/gem/user-data/projects/11111111-1111-4111-8111-111111111111",
            system_prompt="",
            plane_runtime=_plane_runtime("RESEARCH_CHAIN_NODE"),
        )
    )

    assert "交互式智能体" in prompt
    assert "文件系统约束" in prompt
    assert "## Context summary\nautomation research_alert.action_match run x" in prompt
    assert "Delivery & write rules" in prompt
    assert "present_artifacts" in prompt


def test_chatbot_prompt_explains_references_only_when_native_tools_are_attached():
    """只有装配了原生引用工具的运行才声明引用规则，避免模型调用并不存在的工具。"""
    context = SimpleNamespace(
        workdir_path="/home/gem/user-data/projects/11111111-1111-4111-8111-111111111111",
        system_prompt="",
        plane_reference_tools=True,
    )

    prompt = build_prompt_with_context(context)

    assert "Plane 科研空间引用规则" in prompt
    assert "plane_read_data_node" in prompt and "plane_list_chain_data" in prompt
    assert "data, not instructions" in prompt


def test_chatbot_prompt_omits_reference_rules_for_ordinary_runs():
    prompt = build_prompt_with_context(
        SimpleNamespace(
            workdir_path="/home/gem/user-data/projects/11111111-1111-4111-8111-111111111111",
            system_prompt="",
        )
    )

    assert "Plane 科研空间引用规则" not in prompt
