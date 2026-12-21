"""能力摘要的纯函数分支：选择展开、readonly 派生与基础工具。"""

from __future__ import annotations

from types import SimpleNamespace

from yuxi.agents.buildin.chatbot.context import ChatBotContext
from yuxi.services.agent_capability_service import capability_summary_from_config

TOOLS = [
    {"slug": "web_search", "name": "联网搜索", "tags": ["搜索"]},
    {"slug": "ocr_parse_file", "name": "OCR 解析", "tags": []},
    {"slug": "plane_get_context", "name": "读取上下文", "tags": []},
]
SKILLS = [{"slug": "pdf", "name": "PDF"}, {"slug": "docx", "name": "Word"}]
SUBS = [
    SimpleNamespace(slug="general-purpose", name="通用任务", description="兜底", icon=None),
    SimpleNamespace(slug="fact-verifier", name="事实核查员", description="核对", icon="a.png"),
]


DEFAULTS = ChatBotContext()


def _agent(*, is_subagent=False):
    return SimpleNamespace(is_subagent=is_subagent)


def test_all_selection_expands_every_visible_option():
    summary = capability_summary_from_config(
        _agent(), defaults=DEFAULTS, context={"tools": "all", "skills": "all", "subagents": "all"}, tool_options=TOOLS, skill_options=SKILLS, subagents=SUBS, knowledge_count=0
    )
    assert [t["slug"] for t in summary["tools"]] == ["web_search", "ocr_parse_file", "plane_get_context"]
    assert summary["tools"][0]["tags"] == ["搜索"]
    assert [s["name"] for s in summary["skills"]] == ["PDF", "Word"]
    assert summary["subagents"][1] == {"slug": "fact-verifier", "name": "事实核查员", "description": "核对", "icon": "a.png"}
    assert summary["readonly"] is False


def test_fixed_selection_keeps_order_and_falls_back_to_slug_name():
    summary = capability_summary_from_config(
        _agent(), defaults=DEFAULTS, context={"tools": ["ocr_parse_file", "unknown-tool"], "skills": [], "subagents": []}, tool_options=TOOLS, skill_options=SKILLS, subagents=[], knowledge_count=3
    )
    assert [t["name"] for t in summary["tools"]] == ["OCR 解析", "unknown-tool"]
    assert summary["skills"] == [] and summary["subagents"] == [] and summary["knowledges"] == 3


def test_readonly_when_no_local_tools_or_skills():
    """只读 = 主智能体且没有配置任何本地工具与技能（运行时只拿到 Plane 注入的只读工具）。"""
    empty = capability_summary_from_config(
        _agent(), defaults=DEFAULTS, context={"tools": [], "skills": [], "subagents": []}, tool_options=TOOLS, skill_options=[], subagents=[], knowledge_count=0
    )
    assert empty["readonly"] is True
    with_skills = capability_summary_from_config(
        _agent(), defaults=DEFAULTS, context={"tools": [], "skills": ["pdf"], "subagents": []}, tool_options=TOOLS, skill_options=SKILLS, subagents=[], knowledge_count=0
    )
    assert with_skills["readonly"] is False and [s["slug"] for s in with_skills["skills"]] == ["pdf"]
    with_tools = capability_summary_from_config(
        _agent(), defaults=DEFAULTS, context={"tools": ["web_search"], "subagents": []}, tool_options=TOOLS, skill_options=[], subagents=[], knowledge_count=0
    )
    assert with_tools["readonly"] is False
    # 子智能体永远是执行者，不标只读
    sub = capability_summary_from_config(
        _agent(is_subagent=True), defaults=DEFAULTS, context={"tools": [], "skills": []}, tool_options=TOOLS, skill_options=[], subagents=[], knowledge_count=0
    )
    assert sub["readonly"] is False


def test_base_tools_follow_approval_and_subagent_rules():
    default = capability_summary_from_config(
        _agent(), defaults=DEFAULTS, context={}, tool_options=[], skill_options=[], subagents=[], knowledge_count=0
    )
    assert [t["slug"] for t in default["base_tools"]] == ["ls", "read_file", "glob", "grep"]
    trusted = capability_summary_from_config(
        _agent(), defaults=DEFAULTS, context={"tool_approval_mode": "always_trust"}, tool_options=[], skill_options=[], subagents=[], knowledge_count=0
    )
    assert [t["slug"] for t in trusted["base_tools"]] == ["ls", "read_file", "glob", "grep", "write_file", "edit_file", "execute"]
    sub = capability_summary_from_config(
        _agent(is_subagent=True), defaults=DEFAULTS, context={"tool_approval_mode": "always_trust"}, tool_options=[], skill_options=[], subagents=[], knowledge_count=0
    )
    assert [t["slug"] for t in sub["base_tools"]] == ["ls", "read_file", "glob", "grep"]
    assert all(t["name"] for t in trusted["base_tools"])
