"""M3 能力目录、适配器、强制规则与运行契约的失败关闭测试。"""

from __future__ import annotations

import json
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from yuxi.services import bot_collaboration_client, bot_collaboration_service, bot_run_contract_service
from yuxi.services.bot_capability_runtime import (
    CAPABILITY_ADAPTERS,
    CATALOG_SCHEMA_VERSION,
    build_capability_args_schema,
    capability_tool_name,
    negotiate_declared_capabilities,
    parse_catalog,
    tool_surface,
    validate_capability_input,
)
from yuxi.services.bot_collaboration_service import (
    _bounded_projection,
    _operation_fingerprint,
    _operation_id,
)
from yuxi.services.bot_collaboration_contract import collaboration_digest
from yuxi.services.bot_run_contract_service import normalize_collaboration_request
from yuxi.services.bot_collaboration_tools import build_capability_tools
from yuxi.services.bot_errors import BotError
from yuxi.storage.postgres.models_business import BotCollaborationProposal


def _descriptor(**changes):
    payload = {
        "capability_id": "plane.report.submit",
        "version": "1",
        "provider": "plane",
        "protocol_version": 1,
        "title": "提交周报",
        "description": "提交后的周报只读。",
        "action_key": "report.submit",
        "input_schema": {
            "type": "object",
            "additionalProperties": False,
            "required": ["body_markdown"],
            "properties": {
                "body_markdown": {"type": "string", "minLength": 1, "maxLength": 500},
                "reviewer_id": {"type": "string", "format": "uuid"},
            },
        },
        "target_kinds": ["periodic_report"],
        "delivery_kinds": ["DOMAIN_OBJECT"],
        "required_confirmation_rules": ["plane.report.submit.confirmation.v1"],
        "risk": "high",
        "reversible": False,
        "unattended_policy": "forbidden",
        "lifecycle": "active",
        "policy_id": "plane.weekly-report.v1",
    }
    payload.update(changes)
    return payload


def _catalog(*capabilities):
    return {
        "schema_version": CATALOG_SCHEMA_VERSION,
        "catalog_revision": "catalog-rev-1",
        "capabilities": list(capabilities or (_descriptor(),)),
    }


def _incremental_body(*, digest=None):
    snapshot = {
        "trigger_id": "trigger-1",
        "event_key": "research_chain.task_updated",
        "dedup_key": "task:1",
        "occurred_at": "2027-01-01T00:00:00Z",
        "target": {"type": "task", "id": "task-1"},
        "actor_user_id": None,
        "payload": {"status": "ASSIGNED"},
    }
    return {
        "schema_version": "plane-bot-incremental-resolution.v1",
        "resolver_version": "plane-bot-events.v1",
        "provider": "plane",
        "instance_id": "instance-1",
        "scope_revision": "scope-1",
        "events": [
            {
                **snapshot,
                "snapshot_digest": digest or collaboration_digest(snapshot),
                "cursor": "cursor-1",
            }
        ],
        "next_cursor": "cursor-1",
        "truncated": False,
        "resolved_at": "2027-01-01T00:00:00Z",
    }


def test_catalog_negotiates_exact_version_and_installs_mandatory_rule():
    negotiation = negotiate_declared_capabilities(
        parse_catalog(_catalog()),
        [{"capability_id": "plane.report.submit", "version": "1"}],
    )
    installed = negotiation.accepted[("plane.report.submit", "1")]
    surface = tool_surface([installed])

    assert negotiation.fatal is False
    assert surface[0]["name"] == capability_tool_name("plane.report.submit", "1")
    assert surface[0]["name"].startswith("plane_capability_")
    assert surface[0]["name"] != "plane_execute_research_operation"
    assert surface[0]["required_confirmation_rules"] == ["plane.report.submit.confirmation.v1"]
    assert surface[0]["adapter_version"] == CAPABILITY_ADAPTERS[("plane.report.submit", "1")]


async def test_incremental_client_validates_snapshot_digest_and_fields(monkeypatch):
    async def fake_request(*_args, **_kwargs):
        return _incremental_body()

    monkeypatch.setattr(bot_collaboration_client, "_request", fake_request)
    result = await bot_collaboration_client.resolve_incremental(
        object(),
        user=SimpleNamespace(uid="user-1"),
        workspace_id="workspace-1",
        payload={"instance_id": "instance-1"},
    )
    assert result["events"][0]["dedup_key"] == "task:1"

    async def tampered_request(*_args, **_kwargs):
        return _incremental_body(digest="0" * 64)

    monkeypatch.setattr(bot_collaboration_client, "_request", tampered_request)
    with pytest.raises(BotError) as rejected:
        await bot_collaboration_client.resolve_incremental(
            object(),
            user=SimpleNamespace(uid="user-1"),
            workspace_id="workspace-1",
            payload={"instance_id": "instance-1"},
        )
    assert rejected.value.code == "bot_collaboration_unavailable"


@pytest.mark.parametrize(
    "changes, reason",
    [
        ({"capability_id": "plane.unknown.action"}, "adapter_missing"),
        ({"required_confirmation_rules": []}, "rule_missing"),
        ({"required_confirmation_rules": ["plane.report.submit.confirmation.v2"]}, "rule_missing"),
        ({"protocol_version": 2}, "protocol_unsupported"),
        ({"lifecycle": "revoked"}, "capability_unavailable"),
    ],
)
def test_catalog_fails_closed_when_exact_version_or_installation_is_missing(changes, reason):
    descriptor = _descriptor(**changes)
    negotiation = negotiate_declared_capabilities(
        parse_catalog(_catalog(descriptor)),
        [
            {
                "capability_id": descriptor["capability_id"],
                "version": descriptor["version"],
            }
        ],
    )

    assert negotiation.fatal is True
    assert negotiation.accepted == {}
    assert negotiation.rejected[0]["reason"] == reason


def test_unknown_capability_version_is_never_treated_as_current():
    negotiation = negotiate_declared_capabilities(
        parse_catalog(_catalog()),
        [{"capability_id": "plane.report.submit", "version": "2"}],
    )

    assert negotiation.fatal is True
    assert list(negotiation.rejected) == [
        {
            "capability_id": "plane.report.submit",
            "version": "2",
            "reason": "capability_unavailable",
        }
    ]


def test_cancel_capability_cannot_drop_its_installed_rule():
    descriptor = _descriptor(
        capability_id="plane.chain_task.cancel",
        action_key="chain_task.cancel",
        required_confirmation_rules=[],
    )
    negotiation = negotiate_declared_capabilities(
        parse_catalog(_catalog(descriptor)),
        [{"capability_id": "plane.chain_task.cancel", "version": "1"}],
    )

    assert negotiation.fatal is True
    assert negotiation.rejected[0]["reason"] == "rule_missing"


def test_catalog_rejects_unsupported_schema_and_unknown_fields():
    bad_schema = _catalog()
    bad_schema["schema_version"] = "plane-bot-capability-catalog.v2"
    with pytest.raises(BotError) as unsupported:
        parse_catalog(bad_schema)
    assert unsupported.value.code == "bot_collaboration_protocol_unsupported"

    bad_descriptor = _catalog()
    bad_descriptor["capabilities"][0]["mcp_token"] = "must-not-enter"
    with pytest.raises(BotError) as invalid:
        parse_catalog(bad_descriptor)
    assert invalid.value.code == "bot_collaboration_catalog_unavailable"


def test_capability_input_schema_and_langchain_args_model_are_strict():
    descriptor = parse_catalog(_catalog()).capabilities[0]
    schema = descriptor.input_schema

    assert validate_capability_input(schema, {"body_markdown": "周报正文"}) == {"body_markdown": "周报正文"}
    with pytest.raises(BotError):
        validate_capability_input(schema, {"body_markdown": "正文", "unexpected": True})
    with pytest.raises(BotError):
        validate_capability_input(schema, {"body_markdown": "正文", "reviewer_id": "not-a-uuid"})
    with pytest.raises(BotError):
        validate_capability_input(schema, {})

    args_model = build_capability_args_schema(descriptor)
    with pytest.raises(Exception):
        args_model(body_markdown="正文", unexpected=True)


@pytest.mark.asyncio
async def test_prepare_contract_uses_exact_effective_capabilities_and_no_credentials(monkeypatch):
    async def fake_catalog(*_args, **_kwargs):
        return _catalog()

    async def fake_scope(*_args, **_kwargs):
        return {
            "provider": "plane",
            "relation_modes": ["responsible", "mentor"],
            "objects": [
                {
                    "provider": "plane",
                    "kind": "research_chain",
                    "object_id": "chain-1",
                    "version": "v1",
                    "reasons": ["responsible"],
                }
            ],
            "truncated": False,
            "next_cursor": None,
            "policy_revision": "scope-policy",
        }

    async def fake_authorize(*_args, **_kwargs):
        return {
            "catalog_revision": "catalog-rev-1",
            "policy_revision": "policy-1",
            "authorization_ref": "auth-1",
            "effective_capabilities": [
                {"capability_id": "plane.report.submit", "version": "1"},
            ],
            "denied": [],
            "expires_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
        }

    async def fake_target(*_args, **_kwargs):
        return {
            "status": "resolved",
            "target": {
                "provider": "plane",
                "kind": "periodic_report",
                "object_id": "report-1",
                "version": "v1",
            },
            "policy_revision": "target-policy",
        }

    async def fake_delivery(*_args, **_kwargs):
        return {
            "status": "resolved",
            "delivery": {
                "provider": "plane",
                "kind": "DOMAIN_OBJECT",
                "object_id": "report-1",
                "version": "v1",
            },
            "policy_revision": "delivery-policy",
        }

    monkeypatch.setattr("yuxi.services.bot_collaboration_client.fetch_catalog", fake_catalog)
    monkeypatch.setattr("yuxi.services.bot_collaboration_client.resolve_scope", fake_scope)
    monkeypatch.setattr("yuxi.services.bot_collaboration_client.resolve_target", fake_target)
    monkeypatch.setattr("yuxi.services.bot_collaboration_client.resolve_delivery", fake_delivery)
    monkeypatch.setattr("yuxi.services.bot_collaboration_client.authorize_capabilities", fake_authorize)
    instance = SimpleNamespace(id="instance-1", plane_workspace_id="workspace-1")
    user = SimpleNamespace(uid="user-1")

    prepared = await bot_run_contract_service.prepare_collaboration_contract(
        object(),
        instance=instance,
        user=user,
        run_id="run-1",
        intent="提交本人周报",
        collaboration={
            "target": {
                "provider": "plane",
                "kind": "periodic_report",
                "object_id": "report-1",
                "version": "v1",
            },
            "delivery": {
                "provider": "plane",
                "kind": "DOMAIN_OBJECT",
                "object_id": "report-1",
                "version": "v1",
            },
            "declared_capabilities": [{"capability_id": "plane.report.submit", "version": "1"}],
        },
    )
    payload = prepared.contract.model_dump(mode="json", by_alias=True)
    rules = bot_run_contract_service.installed_rules_payload(prepared.negotiation)

    assert prepared.contract.revision == 1
    assert payload["capabilities"] == [{"capability_id": "plane.report.submit", "version": "1"}]
    assert rules == [
        {
            "rule_id": "plane.report.submit.confirmation.v1",
            "rule_version": "v1",
            "capability_id": "plane.report.submit",
            "capability_version": "1",
            "adapter_version": "synlora.plane.report.v1",
        }
    ]
    serialized = str(payload) + str(rules)
    assert "token" not in serialized.lower()
    assert "bearer " not in serialized.lower()
    assert "authorization:" not in serialized.lower()
    assert "cookie" not in serialized.lower()
    assert "http://" not in serialized and "https://" not in serialized


@pytest.mark.asyncio
async def test_prepare_contract_fails_when_declared_capability_is_denied(monkeypatch):
    async def fake_catalog(*_args, **_kwargs):
        return _catalog()

    async def fake_scope(*_args, **_kwargs):
        return {
            "provider": "plane",
            "relation_modes": ["responsible"],
            "objects": [],
            "truncated": False,
            "next_cursor": None,
            "policy_revision": "scope-policy",
        }

    async def fake_authorize(*_args, **_kwargs):
        return {
            "catalog_revision": "catalog-rev-1",
            "policy_revision": "policy-1",
            "authorization_ref": "auth-1",
            "effective_capabilities": [],
            "denied": [
                {
                    "capability_id": "plane.report.submit",
                    "version": "1",
                    "reason": "domain_permission_denied",
                }
            ],
        }

    monkeypatch.setattr("yuxi.services.bot_collaboration_client.fetch_catalog", fake_catalog)
    monkeypatch.setattr("yuxi.services.bot_collaboration_client.resolve_scope", fake_scope)
    monkeypatch.setattr("yuxi.services.bot_collaboration_client.authorize_capabilities", fake_authorize)
    instance = SimpleNamespace(id="instance-1", plane_workspace_id="workspace-1")
    user = SimpleNamespace(uid="user-1")

    with pytest.raises(BotError) as denied:
        await bot_run_contract_service.prepare_collaboration_contract(
            object(),
            instance=instance,
            user=user,
            run_id="run-denied",
            intent="提交本人周报",
            collaboration={"declared_capabilities": [{"capability_id": "plane.report.submit", "version": "1"}]},
        )

    assert denied.value.code == "bot_collaboration_capability_denied"
    assert denied.value.details["reason"] == "domain_permission_denied"


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["extra_effective", "missing_declared"])
async def test_prepare_contract_rejects_authorization_that_disagrees_with_declared(monkeypatch, mode):
    capabilities = _catalog(
        _descriptor(),
        _descriptor(
            capability_id="plane.chain_task.cancel",
            action_key="chain_task.cancel",
            required_confirmation_rules=["plane.chain_task.cancel.confirmation.v1"],
        ),
    )

    async def fake_catalog(*_args, **_kwargs):
        return capabilities

    async def fake_scope(*_args, **_kwargs):
        return {
            "provider": "plane",
            "relation_modes": ["responsible"],
            "objects": [],
            "truncated": False,
            "next_cursor": None,
            "policy_revision": "scope-policy",
        }

    async def fake_authorize(*_args, **_kwargs):
        if mode == "extra_effective":
            effective = [
                {"capability_id": "plane.report.submit", "version": "1"},
                {"capability_id": "plane.chain_task.cancel", "version": "1"},
            ]
            denied = []
        else:
            effective = []
            denied = []
        return {
            "catalog_revision": "catalog-rev-1",
            "policy_revision": "policy-1",
            "authorization_ref": "auth-1",
            "effective_capabilities": effective,
            "denied": denied,
            "expires_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
        }

    monkeypatch.setattr("yuxi.services.bot_collaboration_client.fetch_catalog", fake_catalog)
    monkeypatch.setattr("yuxi.services.bot_collaboration_client.resolve_scope", fake_scope)
    monkeypatch.setattr("yuxi.services.bot_collaboration_client.authorize_capabilities", fake_authorize)
    instance = SimpleNamespace(id="instance-1", plane_workspace_id="workspace-1")
    user = SimpleNamespace(uid="user-1")

    with pytest.raises(BotError) as failure:
        await bot_run_contract_service.prepare_collaboration_contract(
            object(),
            instance=instance,
            user=user,
            run_id="run-authorization-mismatch",
            intent="提交本人周报",
            collaboration={
                "declared_capabilities": [{"capability_id": "plane.report.submit", "version": "1"}],
            },
        )

    assert failure.value.code == "bot_collaboration_capability_denied"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("capability_id", "capability_name", "expected_weekly_names"),
    [
        (
            "plane.report.submit",
            "plane_capability_plane_report_submit_v1",
            [
                "get_weekly_report_context",
                "preview_weekly_report_change",
                "request_weekly_report_change",
                "withdraw_weekly_report_change",
            ],
        ),
        (
            "plane.chain_task.create",
            "plane_capability_plane_chain_task_create_v1",
            [
                "get_weekly_report_context",
                "prepare_weekly_report_operation",
                "execute_weekly_report_operation",
                "get_weekly_report_operation",
                "preview_weekly_report_change",
                "request_weekly_report_change",
                "withdraw_weekly_report_change",
            ],
        ),
    ],
)
async def test_bot_graph_keeps_weekly_compatibility_tools_by_selected_capability(
    monkeypatch, capability_id, capability_name, expected_weekly_names
):
    from yuxi.agents.buildin.chatbot import graph as chatbot_graph

    captured: dict = {}
    capability_tool = SimpleNamespace(name=capability_name)
    support_tool = SimpleNamespace(name="ask_user_question")
    weekly_tools = [
        SimpleNamespace(name="get_weekly_report_context"),
        SimpleNamespace(name="prepare_weekly_report_operation"),
        SimpleNamespace(name="execute_weekly_report_operation"),
        SimpleNamespace(name="get_weekly_report_operation"),
        SimpleNamespace(name="preview_weekly_report_change"),
        SimpleNamespace(name="request_weekly_report_change"),
        SimpleNamespace(name="withdraw_weekly_report_change"),
    ]

    async def fake_runtime_tools(context, *, unattended=False, include_plane_mcp=True):
        assert include_plane_mcp is False
        return []

    async def noop_optional(_context):
        return None

    async def noop_async(*_args, **_kwargs):
        return None

    async def fake_weekly_tools(*_args, **_kwargs):
        return weekly_tools

    monkeypatch.setattr(chatbot_graph, "sync_agent_context_skills", noop_optional)
    monkeypatch.setattr(chatbot_graph, "create_agent_composite_backend", lambda *_a, **_k: object())
    monkeypatch.setattr(chatbot_graph, "resolve_configured_runtime_tools", fake_runtime_tools)
    monkeypatch.setattr(chatbot_graph, "build_capability_tools", lambda *_a, **_k: [capability_tool])
    monkeypatch.setattr(chatbot_graph, "get_tool_instances_by_category", lambda _category: [support_tool])
    monkeypatch.setattr("yuxi.services.plane_mcp_client.build_plane_weekly_report_tools", fake_weekly_tools)
    monkeypatch.setattr(chatbot_graph, "create_agent_filesystem_middleware", lambda *_a, **_k: object())
    monkeypatch.setattr(chatbot_graph, "create_summary_middleware_from_context", lambda *_a, **_k: object())
    monkeypatch.setattr(chatbot_graph, "create_bot_memory_middleware", noop_optional)
    monkeypatch.setattr(chatbot_graph, "create_subagent_task_middleware", noop_optional)
    monkeypatch.setattr(chatbot_graph, "resolve_chat_model_spec", lambda _model: "test/model")
    monkeypatch.setattr(chatbot_graph, "load_chat_model", lambda **_kwargs: object())
    monkeypatch.setattr(chatbot_graph, "build_prompt_with_context", lambda _context: "prompt")
    monkeypatch.setattr(chatbot_graph, "create_agent", lambda **kwargs: captured.update(kwargs) or object())
    agent = chatbot_graph.ChatbotAgent()
    agent._get_checkpointer = noop_async
    context = SimpleNamespace(
        _runtime_prepared=True,
        model=None,
        thread_id="thread-collab",
        uid="user-1",
        tool_approval_mode="always_trust",
        workdir_relative_path="projects/11111111-1111-4111-8111-111111111111",
        tool_token_limit=8,
        plane_reference_tools=False,
        plane_runtime={"weekly_report": {"grant_id": "weekly-m3"}},
        bot_runtime={"kind": "dispatch"},
        bot_collaboration={
            "run_id": "run-1",
            "capability_descriptors": [
                {
                    "name": capability_name,
                    "capability_id": capability_id,
                    "version": "1",
                    "required_confirmation_rules": (
                        ["plane.report.submit.confirmation.v1"] if capability_id == "plane.report.submit" else []
                    ),
                }
            ],
        },
    )

    await agent.get_graph(context=context)

    assert [tool.name for tool in captured["tools"]] == ["ask_user_question", *expected_weekly_names, capability_name]
    approval_middlewares = [middleware for middleware in captured["middleware"] if hasattr(middleware, "interrupt_on")]
    assert any(
        "request_weekly_report_change" in middleware.interrupt_on
        and "withdraw_weekly_report_change" in middleware.interrupt_on
        for middleware in approval_middlewares
    )
    assert all(capability_name not in middleware.interrupt_on for middleware in approval_middlewares)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("capability_id", "version", "action_key", "input_schema", "input_value", "rules"),
    [
        (
            "plane.report.save_draft",
            "1",
            "report.save_draft",
            {
                "type": "object",
                "additionalProperties": False,
                "required": ["body_markdown"],
                "properties": {"body_markdown": {"type": "string", "minLength": 1}},
            },
            {"body_markdown": "# 周报草稿"},
            [],
        ),
        (
            "plane.report.submit",
            "1",
            "report.submit",
            {
                "type": "object",
                "additionalProperties": False,
                "required": ["body_markdown"],
                "properties": {"body_markdown": {"type": "string", "minLength": 1}},
            },
            {"body_markdown": "# 周报\n本周完成"},
            ["plane.report.submit.confirmation.v1"],
        ),
        (
            "plane.chain_task.create",
            "1",
            "chain_task.create",
            {
                "type": "object",
                "additionalProperties": False,
                "required": ["stage_code", "title"],
                "properties": {
                    "stage_code": {"type": "string", "minLength": 1},
                    "title": {"type": "string", "minLength": 1},
                },
            },
            {"stage_code": "S1", "title": "整理实验结果"},
            [],
        ),
        (
            "plane.chain_task.complete",
            "1",
            "chain_task.complete",
            {
                "type": "object",
                "additionalProperties": False,
                "properties": {"comment": {"type": "string"}},
            },
            {"comment": "已完成"},
            [],
        ),
        (
            "plane.chain_task.cancel",
            "1",
            "chain_task.cancel",
            {
                "type": "object",
                "additionalProperties": False,
                "required": ["reason"],
                "properties": {"reason": {"type": "string", "minLength": 1}},
            },
            {"reason": "任务重复"},
            ["plane.chain_task.cancel.confirmation.v1"],
        ),
    ],
)
async def test_capability_tool_only_creates_generic_proposal(
    monkeypatch, capability_id, version, action_key, input_schema, input_value, rules
):
    from yuxi.services import bot_collaboration_tools

    calls: list[dict] = []

    class FakeRepository:
        def __init__(self, _db):
            pass

        async def get_instance(self, _instance_id):
            return SimpleNamespace(id="instance-1")

        async def get_item(self, _item_id):
            return SimpleNamespace(id="item-1")

    class FakeSession:
        async def scalar(self, _statement):
            return SimpleNamespace(uid="user-1")

    @asynccontextmanager
    async def session_context():
        yield FakeSession()

    class FakeManager:
        get_async_session_context = staticmethod(session_context)

    async def fake_create_proposal(db, **kwargs):
        calls.append({"db": db, **kwargs})
        return SimpleNamespace(
            proposal_id="11111111-1111-4111-8111-111111111111",
            proposal_version=1,
            action_key=action_key,
            status="PROPOSED",
            diff={"summary": "等待确认"},
            risk="high" if rules else "medium",
            reversible=False,
            required_rules=rules,
            expires_at=datetime.now(UTC) + timedelta(minutes=15),
        )

    monkeypatch.setattr(bot_collaboration_tools, "BotRepository", FakeRepository)
    monkeypatch.setattr(bot_collaboration_tools, "pg_manager", FakeManager())
    monkeypatch.setattr(bot_collaboration_service, "create_proposal_for_run", fake_create_proposal)
    context = SimpleNamespace(uid="user-1")
    collaboration = {
        "run_id": "run-1",
        "instance_id": "instance-1",
        "item_id": "item-1",
        "capability_descriptors": [
            {
                "name": capability_tool_name(capability_id, version),
                "capability_id": capability_id,
                "version": version,
                "title": action_key,
                "description": "目录能力",
                "input_schema": input_schema,
                "required_confirmation_rules": rules,
            }
        ],
    }
    tools = build_capability_tools(context, collaboration)
    result = await tools[0].ainvoke(input_value)
    payload = json.loads(result)

    assert tools[0].name == capability_tool_name(capability_id, version)
    assert payload["proposal_id"] == "11111111-1111-4111-8111-111111111111"
    assert "input" not in payload
    assert calls[0]["capability_id"] == capability_id
    assert calls[0]["capability_version"] == version
    assert calls[0]["run_id"] == "run-1"


def test_draft_selection_does_not_install_submit_capability():
    draft = _descriptor(
        capability_id="plane.report.save_draft",
        action_key="report.save_draft",
        title="保存周报草稿",
        required_confirmation_rules=[],
    )
    negotiation = negotiate_declared_capabilities(
        parse_catalog(_catalog(draft, _descriptor())),
        [{"capability_id": "plane.report.save_draft", "version": "1"}],
    )

    assert set(negotiation.accepted) == {("plane.report.save_draft", "1")}


def test_contract_runtime_rechecks_expiry_adapter_and_rules():
    descriptor = {
        "capability_id": "plane.report.submit",
        "version": "1",
        "adapter_version": "synlora.plane.report.v1",
        "required_confirmation_rules": ["plane.report.submit.confirmation.v1"],
    }
    installed_rule = {
        "rule_id": "plane.report.submit.confirmation.v1",
        "capability_id": "plane.report.submit",
        "capability_version": "1",
        "adapter_version": "synlora.plane.report.v1",
    }
    active = {
        "expires_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
        "capabilities": [{"capability_id": "plane.report.submit", "version": "1"}],
        "capability_descriptors": [descriptor],
        "installed_rules": [installed_rule],
    }
    expired = {
        "expires_at": (datetime.now(UTC) - timedelta(seconds=1)).isoformat(),
        **{key: value for key, value in active.items() if key != "expires_at"},
    }
    with pytest.raises(BotError) as expiry:
        bot_run_contract_service.validate_contract_runtime_context(expired)
    assert expiry.value.code == "bot_collaboration_proposal_expired"

    missing_adapter = {
        **active,
        "capability_descriptors": [{**descriptor, "adapter_version": "removed"}],
    }
    with pytest.raises(BotError) as adapter:
        bot_run_contract_service.validate_contract_runtime_context(missing_adapter)
    assert adapter.value.code == "bot_collaboration_adapter_missing"

    missing_rule = {
        **active,
        "capability_descriptors": [
            {
                **descriptor,
                "required_confirmation_rules": [],
            }
        ],
    }
    with pytest.raises(BotError) as rule:
        bot_run_contract_service.validate_contract_runtime_context(missing_rule)
    assert rule.value.code == "bot_collaboration_rule_missing"

    missing_descriptor = {
        **active,
        "capabilities": [
            {"capability_id": "plane.report.submit", "version": "1"},
            {"capability_id": "plane.chain_task.cancel", "version": "1"},
        ],
    }
    with pytest.raises(BotError) as coverage:
        bot_run_contract_service.validate_contract_runtime_context(missing_descriptor)
    assert coverage.value.code == "bot_collaboration_adapter_missing"

    bot_run_contract_service.validate_contract_runtime_context(active)


def test_projection_strips_credentials_and_operation_binding_is_stable():
    row = BotCollaborationProposal(
        id="local-1",
        workspace_id="workspace-1",
        instance_id="instance-1",
        item_id="item-1",
        run_id="run-1",
        contract_revision_id="contract-1",
        contract_revision=1,
        proposal_id="proposal-1",
        proposal_version=1,
        capability_id="plane.report.submit",
        capability_version="1",
        action_key="report.submit",
        target={"provider": "plane", "kind": "periodic_report", "object_id": "r-1", "version": "v1"},
        delivery={"provider": "plane", "kind": "DOMAIN_OBJECT", "object_id": "r-1", "version": "v1"},
        input_digest="a" * 64,
        policy_revision="policy-1",
        catalog_revision="catalog-1",
        rule_version="plane.report.submit.confirmation.v1",
        required_rules=["plane.report.submit.confirmation.v1"],
        actor_uid="user-1",
        diff={"summary": "提交周报"},
        risk="high",
        reversible=False,
        status="PROPOSED",
        confirmation_digest="b" * 64,
        expires_at=datetime.now(UTC).replace(tzinfo=None) + timedelta(minutes=15),
    )

    first = _operation_id(row)
    row.confirmation_digest = "c" * 64
    assert _operation_id(row) == first
    assert _operation_fingerprint(row) == _operation_fingerprint(row)

    sanitized = _bounded_projection(
        {
            "summary": "ok",
            "mcp_token": "secret",
            "authorization": "Bearer secret",
            "cookie": "session=secret",
            "host_path": "/home/user/project",
            "safe": {"value": 1},
        }
    )
    assert sanitized == {"summary": "ok", "safe": {"value": 1}}


def test_collaboration_request_is_normalized_before_event_persistence():
    normalized = normalize_collaboration_request(
        {
            "intent": "提交周报",
            "scope": {"relation_modes": ["responsible", "mentor"], "limit": 20},
            "target": {
                "provider": "plane",
                "kind": "periodic_report",
                "object_id": "report-1",
                "version": "v1",
            },
            "delivery": {
                "provider": "plane",
                "kind": "DOMAIN_OBJECT",
                "object_id": "report-1",
                "version": "v1",
            },
            "declared_capabilities": [{"capability_id": "plane.report.submit", "version": "1"}],
        }
    )

    assert normalized["unattended"] is False
    assert normalized["scope"] == {"relation_modes": ["responsible", "mentor"], "limit": 20}
    assert normalized["target"]["object_id"] == "report-1"
    with pytest.raises(BotError):
        normalize_collaboration_request({"scope": {}, "mcp_token": "secret"})
    with pytest.raises(BotError):
        normalize_collaboration_request({"scope": {"relation_modes": ["unknown"]}})
