"""Bot 无值守运行的装配边界：只装配 Plane 注入的只读工具，不注册本地工具。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from yuxi.agents.toolkits.service import resolve_configured_runtime_tools

pytestmark = pytest.mark.unit


def _context(**changes):
    values = {
        "uid": "user-1",
        "thread_id": "thread-1",
        "tools": ["ask_user_question", "execute"],
        "skills": ["some-skill"],
        "preload_skills": [],
        "mcps": ["some-mcp"],
        "subagents": [],
        "knowledges": [],
        "plane_runtime": None,
    }
    values.update(changes)
    return SimpleNamespace(**values)


@pytest.mark.asyncio
async def test_unattended_assembly_registers_no_local_tools():
    tools = await resolve_configured_runtime_tools(_context(), unattended=True)

    assert tools == []


@pytest.mark.asyncio
async def test_unattended_assembly_keeps_only_plane_injected_tools(monkeypatch):
    async def fake_plane_tools(thread_id, plane_mcp, system_context=None):
        return [SimpleNamespace(name="plane_list_nodes")]

    monkeypatch.setattr(
        "yuxi.services.plane_mcp_client.build_plane_runtime_tools",
        fake_plane_tools,
    )
    context = _context(
        plane_runtime={"plane_mcp": {"url": "http://plane/api/mcp/", "allowed_tools": ["plane_list_nodes"]}}
    )

    tools = await resolve_configured_runtime_tools(context, unattended=True)

    assert [tool.name for tool in tools] == ["plane_list_nodes"]


@pytest.mark.asyncio
async def test_memory_upkeep_graph_has_no_tools_even_with_plane_runtime(monkeypatch):
    """记忆整理分支直接使用空工具面，不读取本地或 Plane 工具。"""
    from yuxi.agents.buildin.chatbot import graph as chatbot_graph

    captured: dict = {}

    monkeypatch.setattr(chatbot_graph, "resolve_chat_model_spec", lambda _model: "test/model")
    monkeypatch.setattr(chatbot_graph, "load_chat_model", lambda **_kwargs: object())
    monkeypatch.setattr(chatbot_graph, "build_prompt_with_context", lambda _context: "prompt")

    def fake_create_agent(**kwargs):
        captured["tools"] = kwargs["tools"]
        captured["middlewares"] = kwargs["middleware"]
        return object()

    async def no_tools(*_args, **_kwargs):
        raise AssertionError("记忆整理不应装配工具")

    monkeypatch.setattr(chatbot_graph, "create_agent", fake_create_agent)
    monkeypatch.setattr(chatbot_graph, "resolve_configured_runtime_tools", no_tools)
    agent = chatbot_graph.ChatbotAgent()
    agent._get_checkpointer = lambda: _async_none()
    context = _context(
        _runtime_prepared=True,
        model=None,
        bot_runtime={"kind": "memory_upkeep"},
        plane_runtime={"plane_mcp": {"allowed_tools": ["plane_list_nodes"]}},
    )

    await agent.get_graph(context=context)

    assert captured["tools"] == []
    assert len(captured["middlewares"]) == 3


async def _async_none():
    return None


@pytest.mark.asyncio
async def test_main_chat_without_instances_still_mounts_bot_draft(monkeypatch):
    """没有可派发实例时仍挂 bot_draft，首次创建 Bot 的对话链路才可用。"""
    from yuxi.agents.middlewares import bot_task

    async def empty_instances(**_kwargs):
        return []

    monkeypatch.setattr(bot_task, "bots_enabled", lambda: True)
    monkeypatch.setattr(bot_task, "resolve_dispatchable_instances", empty_instances)
    middleware = await bot_task.create_bot_task_middleware(
        SimpleNamespace(uid="user-1", bot_runtime=None, plane_runtime=None)
    )

    assert middleware is not None
    assert [tool.name for tool in middleware.tools] == ["bot_draft"]
    assert "bot_draft" in middleware.system_prompt
