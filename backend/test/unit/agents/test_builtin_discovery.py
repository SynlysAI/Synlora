"""内置定义发现与失败边界。"""

from importlib import invalidate_caches
import sys

import pytest

from yuxi.agents import buildin, presets
from yuxi.agents.buildin.chatbot.graph import ChatbotAgent
from yuxi.agents.buildin.subagent.graph import SubAgentBackend
from yuxi.services.plane_context_service import DATA_AGENT_RULES
from yuxi.services.skills import shared as skill_service


@pytest.fixture(autouse=True)
def clean_discovery_test_modules():
    """临时模块不能影响其他发现测试。"""
    before = set(sys.modules)
    yield
    for name in set(sys.modules) - before:
        if name.startswith(("yuxi.agents.presets.", "yuxi.agents.buildin.test_")):
            del sys.modules[name]


def test_preset_discovery_includes_shipping_roles():
    """发布内容完整，深度研究保持原有委派关系。"""
    found = {preset.slug: preset for preset in presets.discover_agent_presets()}
    assert set(found) == {
        "default-chatbot",
        "general-purpose",
        "web-search",
        "deep-research",
        "research-explorer",
        "fact-verifier",
        "spec-agent",
        "poly-agent",
        "sciverse",
        "academic-research",
        "plane-alert-judge",
        "plane-topic-patrol",
        "plane-experiment-watch",
        "plane-gfz-patrol",
        "plane-data-analyst",
        "plane-weekly-report",
    }
    assert found["deep-research"].context["subagents"] == ["research-explorer", "fact-verifier"]
    assert found["general-purpose"].context == {"tools": [], "skills": []}
    assert found["plane-alert-judge"].backend_id == "ChatbotAgent"
    assert found["plane-alert-judge"].context["tools"] == []
    patrol = found["plane-topic-patrol"]
    assert patrol.manifest is not None and patrol.manifest.schedule is not None
    assert patrol.manifest.task.roles == ["research.topic_patrol"]
    assert set(patrol.manifest.schedule.params_schema["properties"]) == {
        "lookback_days",
        "max_stages_per_chain",
        "grace_hours",
    }
    assert patrol.context["tools"] == []
    assert found["plane-alert-judge"].context["skills"] == []
    assert found["plane-alert-judge"].context["subagents"] == []
    judge = found["plane-alert-judge"]
    assert "不向用户提问" in judge.context["system_prompt"]
    # 人设 v4：置信度口径、证据纪律、结果信封及顶层字段清单随版本发布；
    # 旧版人设登记在 superseded 列表供已落库预置升级。
    assert "置信度不得高于 0.6" in judge.context["system_prompt"]
    assert "plane-agent-result.v1" in judge.context["system_prompt"]
    assert "findings 恰好一条" in judge.context["system_prompt"]
    assert "顶层字段恰好是 schema、task、run_id、summary、findings 五个" in judge.context["system_prompt"]
    assert "规则硬命中" in judge.context["system_prompt"]
    assert len(judge.superseded_system_prompts) == 6
    assert all(prompt != judge.context["system_prompt"] for prompt in judge.superseded_system_prompts)
    assert len(set(judge.superseded_system_prompts)) == 6
    # 第 1 条是 v4（只做动作不匹配），第 2 条是 v3（实例验收时被模型加顶层字段的那版），最后一条最早。
    assert "顶层字段恰好是" in judge.superseded_system_prompts[0]
    assert "结果种类为 findings" in judge.superseded_system_prompts[1]
    assert "顶层字段恰好是" not in judge.superseded_system_prompts[1]
    assert "输出 JSON 契约由调用方在每条消息中给出" in judge.superseded_system_prompts[2]
    assert "判定语言使用中文，标识保留原文。" in judge.superseded_system_prompts[2]
    assert "判定语言使用中文，引用保留原始标识。" in judge.superseded_system_prompts[5]
    assert judge.bot is not None
    assert judge.bot.automation_defaults is not None
    assert set(judge.bot.automation_defaults.events or []) == {
        "research_chain.stage_submitted",
        "research_chain.material_uploaded",
        "research_chain.task_updated",
    }
    assert judge.bot.notification_defaults is not None
    assert judge.bot.notification_defaults.recipients.roles == ["mentor", "main_pi"]
    assert judge.bot.notification_defaults.escalation.after_hours == 24
    patrol_bot = patrol.bot
    assert patrol_bot is not None and patrol_bot.notification_defaults is not None
    assert patrol_bot.notification_defaults.limits.daily_cap == 5
    assert set(patrol_bot.automation_defaults.params_schema["properties"]) == {
        "lookback_days",
        "max_stages_per_chain",
        "grace_hours",
    }
    experiment = found["plane-experiment-watch"]
    assert experiment.manifest is not None
    assert experiment.manifest.task.roles == ["research.experiment_watch"]
    assert experiment.manifest.task.requires_tools == ["research.experiment_read"]
    assert experiment.bot is not None
    assert experiment.bot.capabilities is not None
    assert experiment.bot.capabilities.roles == ["research.experiment_watch"]
    assert experiment.bot.notification_defaults is not None
    assert experiment.bot.notification_defaults.recipients.roles == ["mentor", "main_pi"]
    # 三个巡检预置默认不写正文，只由派发运行规则放开；旧人设登记在 superseded 列表用于升级。
    for slug in ("plane-topic-patrol", "plane-experiment-watch", "plane-gfz-patrol"):
        preset = found[slug]
        prompt = preset.context["system_prompt"]
        assert "默认不写 report" in prompt
        assert "只有运行规则明确允许时才附带 report" in prompt
        registered = preset.superseded_system_prompts
        assert registered
        assert len(set(registered)) == len(registered)
        assert all(item != prompt for item in registered)
        assert all("schema、task、run_id、summary、findings" in item for item in registered)
        # report 规则之前的老版本用“顶层字段恰好是 … 五个”的写法，也必须登记在案。
        assert any("顶层字段恰好是 schema、task、run_id、summary、findings 五个" in item for item in registered)
    # 课题巡检的人设改过多版：全部已发布版本都要登记，否则旧环境不会升级。
    assert len(found["plane-topic-patrol"].superseded_system_prompts) >= 2
    assert found["plane-weekly-report"].superseded_system_prompts
    assert all(
        not preset.superseded_system_prompts
        for slug, preset in found.items()
        if slug
        not in {
            "plane-alert-judge",
            "plane-topic-patrol",
            "plane-experiment-watch",
            "plane-gfz-patrol",
            "plane-weekly-report",
        }
    )
    gfz = found["plane-gfz-patrol"]
    assert gfz.bot is not None
    assert gfz.bot.capabilities is not None
    assert gfz.bot.capabilities.roles == ["administrative.gfz_patrol", "administrative.query"]
    assert gfz.bot.capabilities.requires_tools == ["administrative.read"]
    assert gfz.bot.surfaces == ["dispatch", "automation"]
    assert gfz.bot.automation_defaults is not None
    assert gfz.bot.automation_defaults.schedule.every == "daily"
    assert set(gfz.bot.automation_defaults.params_schema["properties"]) == {
        "project_query",
        "lookback_days",
        "grace_days",
        "max_projects",
        "max_tasks_per_project",
    }
    assert gfz.manifest is not None
    assert gfz.manifest.task.roles == ["administrative.gfz_patrol", "administrative.query"]
    assert gfz.manifest.task.requires_tools == ["administrative.read"]
    analyst = found["plane-data-analyst"]
    assert analyst.backend_id == "ChatbotAgent"
    assert analyst.context["tools"] == []
    assert analyst.context["skills"] == []
    assert analyst.context["subagents"] == []
    # 数据纪律与运行时注入同源；没有提案工具时只给建议
    assert DATA_AGENT_RULES in analyst.context["system_prompt"]
    assert "没有该工具时只给建议" in analyst.context["system_prompt"]
    assert "最多 10 个" in analyst.context["system_prompt"]
    assert found["web-search"].context["tools"] == ["web_search"]
    assert found["web-search"].context["skills"] == []
    assert found["fact-verifier"].context["tools"] == ["web_search"]
    assert found["fact-verifier"].context["skills"] == []
    assert found["research-explorer"].context["tools"] == ["web_search"]
    assert found["research-explorer"].context["skills"] == ["knowledge-base"]
    assert found["spec-agent"].context["skills"] == ["spec-nmr", "spec-spectra"]
    assert found["poly-agent"].context["skills"] == ["poly-prediction"]
    assert found["sciverse"].context["skills"] == ["sciverse-search"]
    assert found["default-chatbot"].backend_id == "ChatbotAgent"
    assert found["fact-verifier"].backend_id == "SubAgentBackend"


def test_new_preset_file_is_discovered_without_registry(tmp_path, monkeypatch):
    """新增真实模块即可发现，不需要编辑启动入口。"""
    monkeypatch.setattr(presets, "__file__", str(tmp_path / "__init__.py"))
    monkeypatch.setattr(presets, "__path__", [str(tmp_path)])
    (tmp_path / "test_new_role.py").write_text(
        "from yuxi.agents.presets import AgentPreset\n"
        'PRESET = AgentPreset(slug="new-role", name="新增角色", description="测试发现")\n'
    )
    invalidate_caches()
    found = presets.discover_agent_presets()
    assert [(item.slug, item.name) for item in found] == [("new-role", "新增角色")]


@pytest.mark.parametrize(
    ("source", "error", "message"),
    [
        ("PRESET = None\n", TypeError, "必须是 AgentPreset"),
        ('raise RuntimeError("invalid definition")\n', RuntimeError, "invalid definition"),
        ("OTHER = 1\n", AttributeError, "PRESET"),
    ],
)
def test_invalid_preset_is_not_silently_skipped(tmp_path, monkeypatch, source, error, message):
    """无效定义必须阻止发现成功。"""
    monkeypatch.setattr(presets, "__file__", str(tmp_path / "__init__.py"))
    monkeypatch.setattr(presets, "__path__", [str(tmp_path)])
    (tmp_path / "test_invalid_role.py").write_text(source)
    invalidate_caches()
    with pytest.raises(error, match=message):
        presets.discover_agent_presets()


def test_duplicate_preset_slug_is_rejected(tmp_path, monkeypatch):
    """相同 slug 不能由后加载的角色覆盖。"""
    monkeypatch.setattr(presets, "__file__", str(tmp_path / "__init__.py"))
    monkeypatch.setattr(presets, "__path__", [str(tmp_path)])
    for name in ("test_duplicate_a", "test_duplicate_b"):
        (tmp_path / f"{name}.py").write_text(
            "from yuxi.agents.presets import AgentPreset\n"
            'PRESET = AgentPreset(slug="duplicate", name="重复", description="测试")\n'
        )
    invalidate_caches()
    with pytest.raises(ValueError, match="重复的预置 Agent slug: duplicate"):
        presets.discover_agent_presets()


@pytest.mark.parametrize(
    ("context", "backend_id", "message"),
    [
        ({"tools": ["ask_user_question"]}, "ChatbotAgent", "tools"),
        ({"skills": ["deep-research"]}, "ChatbotAgent", "skills"),
        ({"subagents": ["general-purpose"]}, "ChatbotAgent", "subagents"),
        ({}, "SubAgentBackend", "ChatbotAgent"),
    ],
)
def test_plane_automation_preset_rejects_builtin_capabilities(tmp_path, monkeypatch, context, backend_id, message):
    """声明无人值守的预置无论位于哪个目录，都不能自带额外能力。"""
    (tmp_path / "test_bad_automation.py").write_text(
        "from yuxi.agents.manifest import parse_agent_manifest\n"
        "from yuxi.agents.presets import AgentPreset\n"
        "manifest = parse_agent_manifest({'schema': 'synlora-agent-manifest.v1',"
        " 'surfaces': ['schedule'], 'task': {'requires_tools': ['research.read']}})\n"
        f"PRESET = AgentPreset(slug='bad-automation', name='坏定义', description='测试',"
        f" backend_id={backend_id!r}, context={context!r}, manifest=manifest)\n"
    )
    monkeypatch.setattr(presets, "__file__", str(tmp_path / "__init__.py"))
    monkeypatch.setattr(presets, "__path__", [str(tmp_path)])
    invalidate_caches()
    with pytest.raises(ValueError, match=message):
        presets.discover_agent_presets()


def test_explicit_backend_ids_create_independent_instances():
    """后端工厂不共享可变实例状态。"""
    assert buildin.BUILTIN_BACKENDS == {
        "ChatbotAgent": ChatbotAgent,
        "SubAgentBackend": SubAgentBackend,
    }
    for backend_id, expected_type in buildin.BUILTIN_BACKENDS.items():
        first = buildin.get_agent_backend(backend_id)
        second = buildin.get_agent_backend(backend_id)
        assert type(first) is expected_type and type(second) is expected_type
        assert first is not second
        first.test_state = "first-run"
        assert not hasattr(second, "test_state")


def test_unregistered_backend_is_unavailable():
    """未知后端使用明确领域错误，供调用入口映射响应。"""
    with pytest.raises(buildin.AgentBackendNotFoundError, match="UnregisteredBackend"):
        buildin.get_agent_backend("UnregisteredBackend")


@pytest.mark.asyncio
async def test_backend_info_uses_registry_id_after_class_rename(monkeypatch):
    """类名改变不能影响公开的后端 ID。"""

    class RenamedBackend(ChatbotAgent):
        """使用不同 Python 类名模拟内部重命名。"""

    monkeypatch.setattr(buildin, "BUILTIN_BACKENDS", {"stable-backend-id": RenamedBackend})
    infos = await buildin.list_agent_backend_info()
    assert len(infos) == 1
    assert infos[0]["backend_id"] == "stable-backend-id"
    assert "id" not in infos[0]
    assert infos[0]["name"] == "智能助手"


def test_backend_import_does_not_scan_or_create_instances():
    """隔离进程中验证导入只声明能力，不扫描目录或创建后端。"""
    import subprocess

    code = """
from importlib import reload
from unittest.mock import patch
from yuxi.agents import buildin
with patch('pathlib.Path.iterdir', side_effect=AssertionError('directory scan')), \
     patch.object(buildin.ChatbotAgent, '__init__', side_effect=AssertionError('eager instance')):
    reload(buildin)
assert set(buildin.BUILTIN_BACKENDS) == {'ChatbotAgent', 'SubAgentBackend'}
"""
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


@pytest.mark.asyncio
@pytest.mark.parametrize("backend_id", ["ChatbotAgent", "SubAgentBackend"])
async def test_each_graph_uses_its_own_run_context(monkeypatch, backend_id):
    """实际编译并执行两个图，后一个运行不能复用前一个模型或上下文。"""
    from importlib import import_module
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from langchain_core.language_models.fake_chat_models import FakeListChatModel

    backend = buildin.get_agent_backend(backend_id)
    module = import_module(type(backend).__module__)
    monkeypatch.setattr(module, "sync_agent_context_skills", AsyncMock())
    monkeypatch.setattr(module, "resolve_configured_runtime_tools", AsyncMock(return_value=[]))
    monkeypatch.setattr(module, "_build_middlewares", AsyncMock(return_value=[]))
    monkeypatch.setattr(module, "create_agent_composite_backend", lambda _context: object())
    monkeypatch.setattr(module, "resolve_chat_model_spec", lambda spec: spec)
    monkeypatch.setattr(module, "build_prompt_with_context", lambda context: context.thread_id)
    monkeypatch.setattr(
        module,
        "load_chat_model",
        lambda fully_specified_name, session_id, uid: FakeListChatModel(responses=[session_id, uid]),
    )
    monkeypatch.setattr(backend, "_get_checkpointer", AsyncMock(return_value=None))
    graphs = []
    for thread_id, uid in [("first-thread", "first-uid"), ("second-thread", "second-uid")]:
        context = SimpleNamespace(
            _runtime_prepared=True,
            model="test:model",
            thread_id=thread_id,
            uid=uid,
        )
        graph = await backend.get_graph(context=context)
        result = await graph.ainvoke({"messages": [("user", "hello")]})
        assert result["messages"][-1].content == thread_id
        graphs.append(graph)
    assert graphs[0] is not graphs[1]


def test_shipping_skills_keep_required_dependencies():
    """默认知识能力及研究依赖不能因发现重组缺失。"""
    found = {spec["slug"]: spec for spec in skill_service.list_builtin_skill_specs()}
    assert set(found) == {
        "image-gen",
        "html-preview",
        "deep-research",
        "knowledge-base",
        "mysql-reporter",
        "spec-nmr",
        "spec-spectra",
        "poly-prediction",
        "sciverse-search",
        "ars-deep-research",
        "ars-academic-paper",
        "ars-academic-paper-reviewer",
        "ars-academic-pipeline",
    }
    assert found["knowledge-base"]["tool_dependencies"] == [
        "list_kbs",
        "query_kb",
        "find_kb_document",
        "open_kb_document",
        "get_mindmap",
        "search_file",
        "download_kb_file",
    ]
    assert found["deep-research"]["skill_dependencies"] == []
    assert found["mysql-reporter"]["mcp_dependencies"] == []
    assert found["html-preview"]["version"] == "2026.07.23"
    assert found["spec-nmr"]["tool_dependencies"] == [
        "spec_nmr_forward",
        "spec_nmr_reverse",
        "spec_nmr_search",
    ]
    assert found["spec-spectra"]["tool_dependencies"] == [
        "spec_task_nmr",
        "spec_task_ir",
        "spec_task_gpc",
        "spec_task_raman",
        "spec_task_lcms",
    ]
    assert found["poly-prediction"]["tool_dependencies"] == [
        "poly_tg_predict",
        "poly_electrolyte_predict",
        "poly_raman_analyze",
        "poly_reactivity_fit",
        "poly_silicon_bond",
    ]
    assert found["sciverse-search"]["tool_dependencies"] == [
        "sciverse_agentic_search",
        "sciverse_content",
        "sciverse_resource",
        "sciverse_meta_catalog",
        "sciverse_meta_search",
    ]


def test_builtin_skill_tool_dependencies_resolve():
    """每个内置技能声明的工具依赖都必须是已注册的工具名。"""
    from yuxi.agents.toolkits.registry import get_all_tool_instances

    registered = {t.name for t in get_all_tool_instances()}
    for spec in skill_service.list_builtin_skill_specs():
        for tool_name in spec["tool_dependencies"]:
            assert tool_name in registered, f"{spec['slug']} 依赖未注册的工具 {tool_name}"


def test_synlora_tools_never_leak_into_default_buildin_category():
    """Synlora 迁移工具用专属 category，不得进入默认 all 工具集。

    一旦误改为 buildin，18 个谱图/文献工具会静默出现在所有普通智能体
    的默认工具列表与前端工具选择器中。
    """
    from yuxi.agents.toolkits.service import get_tool_instances_by_category

    buildin_names = {t.name for t in get_tool_instances_by_category("buildin")}
    leaked = [name for name in buildin_names if name.startswith(("spec_", "poly_", "sciverse_"))]
    assert leaked == [], f"以下工具泄漏进 buildin category: {leaked}"


@pytest.mark.asyncio
async def test_runtime_tools_always_register_present_artifacts_and_result_reader(monkeypatch):
    """交付与大结果续读不能依赖智能体手动勾选，否则模型会回退到命令解析。"""
    from types import SimpleNamespace

    from yuxi.agents.toolkits.service import resolve_configured_runtime_tools

    monkeypatch.setattr("yuxi.agents.skills.runtime.resolve_skill_gated_tools", lambda _context: [])
    context = SimpleNamespace(tools=["ocr_parse_file"], mcps=[], plane_runtime=None, thread_id="thread-1")
    tools = await resolve_configured_runtime_tools(context)
    assert {"present_artifacts", "read_tool_result"} <= {tool.name for tool in tools}


@pytest.mark.asyncio
async def test_web_search_selection_also_registers_web_fetch(monkeypatch):
    """仅勾选 web_search 的智能体也要获得受控的公开网页读取工具。"""
    from types import SimpleNamespace

    from yuxi.agents.toolkits import service as toolkit_service

    fake_tools = [
        SimpleNamespace(name="web_search"),
        SimpleNamespace(name="web_fetch"),
        SimpleNamespace(name="read_tool_result"),
        SimpleNamespace(name="present_artifacts"),
    ]
    monkeypatch.setattr(toolkit_service, "get_tool_instances_by_category", lambda _category: fake_tools)
    monkeypatch.setattr("yuxi.agents.skills.runtime.resolve_skill_gated_tools", lambda _context: [])
    context = SimpleNamespace(tools=["web_search"], mcps=[], plane_runtime=None, thread_id="thread-1")

    tools = await toolkit_service.resolve_configured_runtime_tools(context)

    assert [tool.name for tool in tools] == [
        "web_search",
        "present_artifacts",
        "read_tool_result",
        "web_fetch",
    ]


@pytest.mark.asyncio
async def test_unattended_runtime_tools_only_include_plane_readonly(monkeypatch):
    """定时运行只装配 Plane 注入的只读工具：本地内置、交付、用户 MCP、Skill 工具都不注册。"""
    from types import SimpleNamespace

    from yuxi.agents.toolkits.service import resolve_configured_runtime_tools

    plane_tool = SimpleNamespace(name="plane_get_context")

    async def fake_build(thread_id, plane_mcp, **_kwargs):
        assert thread_id == "thread-1"
        assert plane_mcp == {"url": "http://plane.test/mcp/"}
        return [plane_tool]

    async def fake_mcp_tools(_name):
        raise AssertionError("无人值守运行不应加载用户 MCP")

    monkeypatch.setattr("yuxi.agents.skills.runtime.resolve_skill_gated_tools", lambda _context: [])
    monkeypatch.setattr("yuxi.services.plane_mcp_client.build_plane_runtime_tools", fake_build)
    monkeypatch.setattr("yuxi.agents.mcp.service.get_enabled_mcp_tools", fake_mcp_tools)
    context = SimpleNamespace(
        tools=["ocr_parse_file"],
        mcps=["some-mcp"],
        plane_runtime={"plane_mcp": {"url": "http://plane.test/mcp/"}},
        thread_id="thread-1",
    )

    tools = await resolve_configured_runtime_tools(context, unattended=True)

    assert [tool.name for tool in tools] == ["plane_get_context"]


@pytest.mark.asyncio
async def test_schedule_surface_graph_uses_isolated_assembly(monkeypatch):
    """surface=schedule 的运行走隔离装配：只带 Plane 只读工具与三个中间件，不进通用中间件。"""
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    backend = buildin.get_agent_backend("ChatbotAgent")
    module = type(backend).__module__
    import importlib

    graph_module = importlib.import_module(module)
    monkeypatch.setattr(graph_module, "sync_agent_context_skills", AsyncMock())
    monkeypatch.setattr(graph_module, "_build_middlewares", AsyncMock(return_value=[]))
    monkeypatch.setattr(graph_module, "create_agent_composite_backend", lambda _context: object())
    monkeypatch.setattr(graph_module, "resolve_chat_model_spec", lambda spec: spec)
    monkeypatch.setattr(graph_module, "build_prompt_with_context", lambda context: context.thread_id)
    monkeypatch.setattr(graph_module, "load_chat_model", lambda **_kwargs: object())
    monkeypatch.setattr(backend, "_get_checkpointer", AsyncMock(return_value=None))

    seen = {}

    async def fake_resolve(context, *, unattended=False):
        seen["unattended"] = unattended
        return []

    monkeypatch.setattr(graph_module, "resolve_configured_runtime_tools", fake_resolve)
    captured = {}
    monkeypatch.setattr(
        graph_module,
        "create_agent",
        lambda **kwargs: captured.update(kwargs) or object(),
    )

    context = SimpleNamespace(
        _runtime_prepared=True,
        model="test:model",
        thread_id="thread-1",
        uid="uid-1",
        plane_runtime={"surface": "schedule", "plane_mcp": {"url": "http://plane.test/mcp/"}},
    )
    await backend.get_graph(context=context)

    assert seen["unattended"] is True
    middleware_names = [type(item).__name__ for item in captured["middleware"]]
    assert middleware_names == ["PatchToolCallsMiddleware", "NetworkRetryMiddleware", "TokenUsageMiddleware"]
