"""专用周报 Bot 的预置、人工派发装配与令牌隔离。"""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from langchain_core.messages import AIMessage

from yuxi.agents import bot_manifest
from yuxi.agents.buildin.chatbot import graph as chatbot_graph
from yuxi.agents.buildin.chatbot.prompt import build_prompt_with_context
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
    assert action["enum"] == ["read", "save_draft", "submit", "change_period", "void"]
    assert {
        "source_period_key",
        "target_period_key",
        "reason_code",
        "reason",
    } <= set(preset.bot.automation_defaults.params_schema["properties"])


def test_weekly_report_prompt_omits_generic_filesystem_and_bot_dispatch_rules():
    context = SimpleNamespace(
        system_prompt="WEEKLY_REPORT_CUSTOM_PROMPT",
        bot_runtime={"kind": "dispatch"},
        plane_runtime={"weekly_report": {"grant_id": "weekly-grant"}},
        workdir_path="",
    )

    prompt = build_prompt_with_context(context)

    assert "WEEKLY_REPORT_CUSTOM_PROMPT" in prompt
    assert "文件系统约束" not in prompt
    assert "# Bot Run Rules" not in prompt


def test_weekly_report_registers_legacy_prompts_for_existing_agents():
    preset = get_agent_preset("plane-weekly-report")
    assert preset is not None
    superseded = preset.superseded_system_prompts
    assert len(superseded) == 2
    assert any("change_period" not in prompt for prompt in superseded)
    assert any(
        "change_period" in prompt and "不要使用 report_id、period_key 或 from_period_key" not in prompt
        for prompt in superseded
    )
    current = preset.context["system_prompt"]
    assert "不要使用 report_id、period_key 或 from_period_key 作为 preview 输入字段" in current
    assert "expected_revision（仅 request 需要）" in current
    assert current not in superseded


def test_weekly_report_support_tool_exists_in_real_buildin_registry():
    names = {str(tool.name) for tool in chatbot_graph.get_tool_instances_by_category("buildin")}
    assert set(chatbot_graph.WEEKLY_REPORT_SUPPORT_TOOL_NAMES) <= names


@pytest.mark.asyncio
async def test_dispatch_graph_adds_only_weekly_report_tools(monkeypatch):
    captured = {}
    weekly_tool = SimpleNamespace(name="get_weekly_report_context")
    support_tools = [SimpleNamespace(name="ask_user_question")]

    async def fake_weekly_tools(thread_id, config, **_kwargs):
        assert thread_id == "thread-weekly"
        assert config["grant_id"] == "grant-weekly"
        return [weekly_tool]

    async def forbidden_runtime_tools(*_args, **_kwargs):
        raise AssertionError("周报运行不能装配通用运行时工具")

    monkeypatch.setattr(chatbot_graph, "sync_agent_context_skills", forbidden_runtime_tools)
    monkeypatch.setattr(chatbot_graph, "create_agent_composite_backend", _forbidden_backend)
    monkeypatch.setattr(chatbot_graph, "resolve_configured_runtime_tools", forbidden_runtime_tools)
    monkeypatch.setattr(chatbot_graph, "get_tool_instances_by_category", lambda _category: support_tools)
    monkeypatch.setattr("yuxi.services.plane_mcp_client.build_plane_weekly_report_tools", fake_weekly_tools)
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

    assert [tool.name for tool in captured["tools"]] == [
        "ask_user_question",
        "get_weekly_report_context",
    ]
    approval = next(middleware for middleware in captured["middleware"] if hasattr(middleware, "interrupt_on"))
    assert set(approval.interrupt_on) == {
        "execute_weekly_report_operation",
        "request_weekly_report_change",
        "withdraw_weekly_report_change",
    }

    allowlist = next(
        middleware
        for middleware in captured["middleware"]
        if middleware.__class__.__name__ == "StrictToolAllowlistMiddleware"
    )
    blocked = await allowlist.awrap_tool_call(
        SimpleNamespace(tool_call={"name": "execute", "id": "call-execute"}),
        lambda _request: pytest.fail("未授权工具不应进入执行器"),
    )
    assert blocked.status == "error"
    assert blocked.additional_kwargs["tool_allowlist"]["reason"] == "tool_not_allowed"


@pytest.mark.asyncio
async def test_interactive_chat_with_weekly_report_keeps_generic_tools_and_approval(monkeypatch):
    """普通交互会话可叠加周报工具并保留通用工具，写入仍进入人工审批。"""
    captured = {}
    generic_tool = SimpleNamespace(name="plane_get_context")
    weekly_tool = SimpleNamespace(name="get_weekly_report_context")

    async def fake_weekly_tools(thread_id, config, **_kwargs):
        assert thread_id == "thread-chat"
        assert config["grant_id"] == "grant-weekly"
        return [weekly_tool]

    async def fake_generic(context, *, unattended=False):
        assert unattended is False
        return [generic_tool]

    async def noop_optional(_context):
        return None

    monkeypatch.setattr(chatbot_graph, "sync_agent_context_skills", noop_optional)
    monkeypatch.setattr(chatbot_graph, "create_agent_composite_backend", lambda *_a, **_k: object())
    monkeypatch.setattr(chatbot_graph, "resolve_configured_runtime_tools", fake_generic)
    monkeypatch.setattr(chatbot_graph, "create_agent_filesystem_middleware", lambda *_a, **_k: object())
    monkeypatch.setattr(chatbot_graph, "create_summary_middleware_from_context", lambda *_a, **_k: object())
    monkeypatch.setattr(chatbot_graph, "create_memory_middleware", noop_optional)
    monkeypatch.setattr(chatbot_graph, "create_bot_task_middleware", noop_optional)
    monkeypatch.setattr(chatbot_graph, "create_bot_memory_middleware", noop_optional)
    monkeypatch.setattr(chatbot_graph, "create_subagent_task_middleware", noop_optional)
    monkeypatch.setattr("yuxi.services.plane_mcp_client.build_plane_weekly_report_tools", fake_weekly_tools)
    monkeypatch.setattr(chatbot_graph, "resolve_chat_model_spec", lambda _model: "test/model")
    monkeypatch.setattr(chatbot_graph, "load_chat_model", lambda **_kwargs: object())
    monkeypatch.setattr(chatbot_graph, "build_prompt_with_context", lambda _context: "prompt")
    monkeypatch.setattr(chatbot_graph, "create_agent", lambda **kwargs: captured.update(kwargs) or object())
    agent = chatbot_graph.ChatbotAgent()
    agent._get_checkpointer = lambda: _async_none()
    context = SimpleNamespace(
        _runtime_prepared=True,
        model=None,
        thread_id="thread-chat",
        uid="user-1",
        tool_approval_mode="always_trust",
        workdir_relative_path="projects/11111111-1111-4111-8111-111111111111",
        tool_token_limit=8,
        plane_reference_tools=False,
        plane_runtime={
            "weekly_report": {"grant_id": "grant-weekly"},
            "plane_mcp": {"url": "http://plane.test/mcp/", "allowed_tools": ["plane_get_context"]},
        },
    )

    await agent.get_graph(context=context)

    assert [tool.name for tool in captured["tools"]] == ["plane_get_context", "get_weekly_report_context"]
    approval = next(middleware for middleware in captured["middleware"] if hasattr(middleware, "interrupt_on"))
    assert "execute_weekly_report_operation" in approval.interrupt_on
    assert "request_weekly_report_change" in approval.interrupt_on

    with pytest.raises(ValueError, match="封闭装配"):
        await chatbot_graph._build_middlewares(context, object(), bot_run=True)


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


def test_weekly_report_forces_approval_even_with_always_trust():
    """实例设置不能关闭周报执行审批；真实中间件必须拦截执行工具。"""
    context = SimpleNamespace(
        tool_approval_mode="always_trust",
        model_retry_times=2,
    )

    middlewares = chatbot_graph._build_weekly_report_middlewares(
        context,
        allowed_tool_names={"execute_weekly_report_operation"},
    )

    approval = next(item for item in middlewares if hasattr(item, "interrupt_on"))
    assert set(approval.interrupt_on) == {
        "execute_weekly_report_operation",
        "request_weekly_report_change",
        "withdraw_weekly_report_change",
    }


def test_weekly_execute_decision_expires_with_short_lived_grant():
    """周报执行审批不能使用比周报令牌更长的 24 小时默认期限。"""
    chunk = {
        "status": "human_approval_required",
        "approval": {"action_requests": [{"name": "execute_weekly_report_operation", "args": {}}]},
    }
    change_chunk = {
        "status": "human_approval_required",
        "approval": {
            "action_requests": [
                {
                    "name": "request_weekly_report_change",
                    "args": {
                        "kind": "PERIOD_MAPPING",
                        "reason": "误选周期",
                        "items": [{"source_period_key": "2026-W52", "target_period_key": "2026-W51"}],
                    },
                }
            ]
        },
    }
    generic = {
        "status": "human_approval_required",
        "approval": {"action_requests": [{"name": "execute", "args": {}}]},
    }

    weekly = bot_run_service.build_decision_from_interrupt(
        chunk,
        run_id="run-weekly",
        required_actor_uid="user-weekly",
    )
    default = bot_run_service.build_decision_from_interrupt(
        generic,
        run_id="run-default",
        required_actor_uid="user-default",
    )

    weekly_expiry = datetime.fromisoformat(weekly["expires_at"].replace("Z", "+00:00"))
    default_expiry = datetime.fromisoformat(default["expires_at"].replace("Z", "+00:00"))
    assert timedelta(0) < weekly_expiry - datetime.now(UTC) <= timedelta(hours=1)
    assert default_expiry - weekly_expiry > timedelta(hours=12)
    change = bot_run_service.build_decision_from_interrupt(
        change_chunk,
        run_id="run-weekly-change",
        required_actor_uid="user-weekly",
    )
    change_expiry = datetime.fromisoformat(change["expires_at"].replace("Z", "+00:00"))
    assert timedelta(0) < change_expiry - datetime.now(UTC) <= timedelta(hours=1)
    assert change["tool"]["resource"] == "周期纠正：2026-W52 → 2026-W51；原因：误选周期"
    short = bot_run_service.build_decision_from_interrupt(
        chunk,
        run_id="run-weekly",
        required_actor_uid="user-weekly",
        expires_at=datetime.now(UTC) + timedelta(minutes=5),
    )
    short_expiry = datetime.fromisoformat(short["expires_at"].replace("Z", "+00:00"))
    assert timedelta(minutes=4) < short_expiry - datetime.now(UTC) <= timedelta(minutes=5)


async def _async_none(*_args, **_kwargs):
    return None


def _forbidden_backend(_context):
    raise AssertionError("周报运行不能创建通用沙盒后端")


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


def test_weekly_change_request_is_really_interrupted_by_hitl():
    middleware = create_tool_approval_middleware("default", plane_bound=True)
    message = AIMessage(
        content="",
        tool_calls=[
            {
                "name": "request_weekly_report_change",
                "args": {"kind": "VOID"},
                "id": "call-change",
                "type": "tool_call",
            }
        ],
    )
    with patch(
        "langchain.agents.middleware.human_in_the_loop.interrupt",
        return_value={"decisions": [{"type": "approve"}]},
    ) as interrupt:
        result = middleware.after_model({"messages": [message]}, None)
    assert interrupt.called is True
    assert result["messages"][0].tool_calls[0]["name"] == "request_weekly_report_change"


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


def test_extract_result_envelope_tolerates_unescaped_newlines_in_markdown():
    text = (
        '{"schema":"plane-agent-result.v1","task":"research.weekly_report",'
        '"run_id":"bot:item-1","summary":"周报已保存","report":{"markdown":"## 本周完成\n\nline"}}'
    )
    envelope = bot_run_service.extract_result_envelope(text)
    assert envelope is not None
    assert envelope["report"]["markdown"] == "## 本周完成\n\nline"
