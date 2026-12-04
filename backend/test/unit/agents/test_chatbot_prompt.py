from types import SimpleNamespace

from yuxi.agents.buildin.chatbot.prompt import PROMPT, build_prompt_with_context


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
