"""专用周报 Bot 的预置、人工派发装配与令牌隔离。"""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from langchain_core.messages import AIMessage

from yuxi.agents import bot_manifest
from yuxi.agents.buildin.chatbot import graph as chatbot_graph
from yuxi.agents.presets import get_agent_preset
from yuxi.agents.tool_approval import create_tool_approval_middleware
from yuxi.services import bot_run_service

pytestmark = pytest.mark.unit


def test_weekly_report_preset_is_dispatch_only_and_role_is_reserved():
    preset = get_agent_preset("plane-weekly-report")
    assert preset is not None
    assert preset.bot.surfaces == ["dispatch"]
    assert preset.bot.capabilities.roles == ["research.weekly_report"]
    assert preset.bot.capabilities.result_kind == "report"
    assert "research.weekly_report" in bot_manifest.BUILTIN_ROLE_PREFIXES
    assert preset.bot.automation_defaults.schedule is None
    action = preset.bot.automation_defaults.params_schema["properties"]["action"]
    assert action["default"] == "save_draft"
    assert action["enum"] == ["read", "save_draft", "submit"]


@pytest.mark.asyncio
async def test_dispatch_graph_adds_only_weekly_report_tools(monkeypatch):
    captured = {}
    weekly_tool = SimpleNamespace(name="get_weekly_report_context")

    async def fake_weekly_tools(thread_id, config):
        assert thread_id == "thread-weekly"
        assert config["grant_id"] == "grant-weekly"
        return [weekly_tool]

    monkeypatch.setattr(chatbot_graph, "sync_agent_context_skills", _async_none)
    monkeypatch.setattr(chatbot_graph, "create_agent_composite_backend", lambda _context: object())
    monkeypatch.setattr(chatbot_graph, "resolve_configured_runtime_tools", _empty_tools)
    monkeypatch.setattr("yuxi.services.plane_mcp_client.build_plane_weekly_report_tools", fake_weekly_tools)
    monkeypatch.setattr(chatbot_graph, "_build_middlewares", _empty_list)
    monkeypatch.setattr(chatbot_graph, "resolve_chat_model_spec", lambda _model: "test/model")
    monkeypatch.setattr(chatbot_graph, "load_chat_model", lambda **_kwargs: object())
    monkeypatch.setattr(chatbot_graph, "build_prompt_with_context", lambda _context: "prompt")
    monkeypatch.setattr(
        chatbot_graph,
        "create_agent",
        lambda **kwargs: captured.update(kwargs) or object(),
    )
    agent = chatbot_graph.ChatbotAgent()
    agent._get_checkpointer = lambda: _async_none()
    context = SimpleNamespace(
        _runtime_prepared=True,
        model=None,
        thread_id="thread-weekly",
        uid="user-1",
        bot_runtime={"kind": "dispatch"},
        plane_runtime={"weekly_report": {"grant_id": "grant-weekly"}},
    )

    await agent.get_graph(context=context)

    assert [tool.name for tool in captured["tools"]] == ["get_weekly_report_context"]

    async def conflicting_tools(*_args, **_kwargs):
        return [SimpleNamespace(name="execute_weekly_report_operation")]

    monkeypatch.setattr(chatbot_graph, "resolve_configured_runtime_tools", conflicting_tools)
    monkeypatch.setattr(
        "yuxi.services.plane_mcp_client.build_plane_weekly_report_tools",
        conflicting_tools,
    )
    with pytest.raises(ValueError, match="工具名"):
        await agent.get_graph(context=context)


def test_weekly_token_never_enters_persisted_plane_runtime():
    instance = SimpleNamespace(id="instance-1", plane_workspace_id="workspace-1")
    runtime = bot_run_service.bot_plane_runtime(
        instance=instance,
        grant={
            "run_grant_id": "grant-1",
            "expires_at": "2026-12-27T06:00:00Z",
            "weekly_report": {
                "url": "https://plane.test/weekly-report-agent/mcp/",
                "grant_id": "weekly-grant-1",
                "token": "pwr_do_not_persist",
                "allowed_actions": ["read_reports", "save_draft"],
                "allowed_tools": ["get_weekly_report_context"],
            },
        },
    )
    assert runtime["weekly_report"]["grant_id"] == "weekly-grant-1"
    assert "token" not in runtime["weekly_report"]
    assert "pwr_do_not_persist" not in str(runtime)


@pytest.mark.asyncio
async def test_weekly_report_forces_approval_even_with_always_trust(monkeypatch):
    """实例设置不能关闭周报执行审批；真实中间件必须拦截执行工具。"""
    monkeypatch.setattr(chatbot_graph, "create_agent_filesystem_middleware", lambda *_args, **_kwargs: object())
    monkeypatch.setattr(chatbot_graph, "create_summary_middleware_from_context", lambda *_args, **_kwargs: object())
    monkeypatch.setattr(chatbot_graph, "create_bot_memory_middleware", _async_none)
    monkeypatch.setattr(chatbot_graph, "create_subagent_task_middleware", _async_none)
    context = SimpleNamespace(
        tool_approval_mode="always_trust",
        workdir_relative_path="projects/weekly",
        plane_runtime={"weekly_report": {"grant_id": "grant-weekly"}},
    )

    middlewares = await chatbot_graph._build_middlewares(context, object(), bot_run=True)

    approval = next(item for item in middlewares if hasattr(item, "interrupt_on"))
    assert "execute_weekly_report_operation" in approval.interrupt_on
    assert "prepare_weekly_report_operation" not in approval.interrupt_on


def test_weekly_execute_decision_expires_with_short_lived_grant():
    """周报执行审批不能使用比周报令牌更长的 24 小时默认期限。"""
    chunk = {
        "status": "human_approval_required",
        "approval": {"action_requests": [{"name": "execute_weekly_report_operation", "args": {}}]},
    }
    generic = {
        "status": "human_approval_required",
        "approval": {"action_requests": [{"name": "execute", "args": {}}]},
    }

    weekly = bot_run_service.build_decision_from_interrupt(chunk, run_id="run-weekly")
    default = bot_run_service.build_decision_from_interrupt(generic, run_id="run-default")

    weekly_expiry = datetime.fromisoformat(weekly["expires_at"].replace("Z", "+00:00"))
    default_expiry = datetime.fromisoformat(default["expires_at"].replace("Z", "+00:00"))
    assert timedelta(0) < weekly_expiry - datetime.now(UTC) <= timedelta(hours=1)
    assert default_expiry - weekly_expiry > timedelta(hours=12)
    short = bot_run_service.build_decision_from_interrupt(
        chunk,
        run_id="run-weekly",
        expires_at=datetime.now(UTC) + timedelta(minutes=5),
    )
    short_expiry = datetime.fromisoformat(short["expires_at"].replace("Z", "+00:00"))
    assert timedelta(minutes=4) < short_expiry - datetime.now(UTC) <= timedelta(minutes=5)


async def _async_none(*_args, **_kwargs):
    return None


async def _empty_tools(*_args, **_kwargs):
    return []


async def _empty_list(*_args, **_kwargs):
    return []


def test_weekly_runtime_uses_allowlist_and_rejects_non_dict():
    instance = SimpleNamespace(id="instance-1", plane_workspace_id="workspace-1")
    grant = {
        "weekly_report": {
            "url": "https://plane.test/weekly-report-agent/mcp/",
            "grant_id": "grant-1",
            "token": "pwr_secret",
            "access_token": "must_not_persist",
            "allowed_actions": ["read_reports"],
            "allowed_tools": ["get_weekly_report_context"],
            "expires_at": "2026-12-27T06:00:00Z",
        }
    }
    runtime = bot_run_service.bot_plane_runtime(instance=instance, grant=grant)
    assert runtime["weekly_report"] == {
        "url": "https://plane.test/weekly-report-agent/mcp/",
        "grant_id": "grant-1",
        "allowed_actions": ["read_reports"],
        "allowed_tools": ["get_weekly_report_context"],
        "expires_at": "2026-12-27T06:00:00Z",
    }
    with pytest.raises(bot_run_service.BotError):
        bot_run_service.bot_plane_runtime(instance=instance, grant={"weekly_report": "invalid"})


def test_weekly_execute_is_really_interrupted_by_hitl():
    middleware = create_tool_approval_middleware("default", plane_bound=True)
    message = AIMessage(
        content="",
        tool_calls=[{"name": "execute_weekly_report_operation", "args": {}, "id": "call-1", "type": "tool_call"}],
    )
    with patch(
        "langchain.agents.middleware.human_in_the_loop.interrupt",
        return_value={"decisions": [{"type": "approve"}]},
    ) as interrupt:
        result = middleware.after_model({"messages": [message]}, None)
    assert interrupt.called is True
    assert result["messages"][0].tool_calls[0]["name"] == "execute_weekly_report_operation"


def test_weekly_report_envelope_validation():
    item = SimpleNamespace(id="item-1")
    valid = {
        "schema": "plane-agent-result.v1",
        "task": "research.weekly_report",
        "run_id": "bot:item-1",
        "summary": "周报已保存",
        "report": {"markdown": "## 本周完成\n\n完成验证。"},
    }
    assert bot_run_service.valid_weekly_report_envelope(valid, item=item) is True
    assert bot_run_service.valid_weekly_report_envelope({**valid, "report": {}}, item=item) is False
    assert bot_run_service.valid_weekly_report_envelope({**valid, "run_id": "bot:other"}, item=item) is False
