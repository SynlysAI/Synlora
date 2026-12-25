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
    context = _context(plane_runtime={"plane_mcp": {"url": "http://plane/api/mcp/", "allowed_tools": ["plane_list_nodes"]}})

    tools = await resolve_configured_runtime_tools(context, unattended=True)

    assert [tool.name for tool in tools] == ["plane_list_nodes"]
