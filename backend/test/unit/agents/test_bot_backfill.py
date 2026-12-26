"""Bot 声明回填的派生规则与只补缺失约束。"""

from __future__ import annotations

from yuxi.services.bot_backfill import plan_agent_backfill
from yuxi.storage.postgres.models_business import Agent


def _agent(**changes) -> Agent:
    values = {
        "slug": "custom-bot",
        "backend_id": "ChatbotAgent",
        "name": "自定义巡检",
        "description": "巡检研究链的进度风险。",
        "icon": None,
        "config_json": {"context": {}},
        "is_subagent": False,
        "created_by": "u-1",
    }
    values.update(changes)
    return Agent(**values)


def test_backfill_derives_surfaces_capabilities_and_default_avatar():
    """有 v1 清单时从 chat/schedule 与 task 派生入口和能力。"""
    agent = _agent(
        icon="patrol-hound",
        config_json={
            "context": {},
            "manifest": {
                "schema": "synlora-agent-manifest.v1",
                "surfaces": ["chat", "schedule"],
                "task": {
                    "roles": ["custom.patrol"],
                    "requires_tools": ["research.read"],
                    "result_kind": "findings",
                },
                "schedule": {
                    "scope": "workspace",
                    "default": {"every": "daily", "at": "08:00", "timezone": "Asia/Shanghai"},
                },
            },
        },
    )

    decision = plan_agent_backfill(agent)

    assert decision.reason_code == ""
    assert decision.declaration["purpose"] == "巡检研究链的进度风险。"
    assert "purpose_pending" not in decision.declaration
    assert decision.declaration["avatar"] == {"kind": "builtin", "key": "patrol-hound"}
    assert decision.declaration["category"] == "patrol"
    assert decision.declaration["surfaces"] == ["dispatch", "automation"]
    assert decision.declaration["capabilities"] == {
        "roles": ["custom.patrol"],
        "requires_tools": ["research.read"],
        "result_kind": "findings",
    }
    assert decision.declaration["automation_defaults"]["schedule"] == {
        "every": "daily",
        "at": "08:00",
        "timezone": "Asia/Shanghai",
    }


def test_backfill_empty_description_uses_name_and_marks_pending():
    """描述为空时保留名称作为 purpose，并显式标记待补；无清单保留派发入口。"""
    agent = _agent(description="", config_json={"context": {}, "installed_from": "source-bot"})

    decision = plan_agent_backfill(agent)

    assert decision.declaration["purpose"] == "自定义巡检"
    assert decision.declaration["purpose_pending"] is True
    assert decision.declaration["surfaces"] == ["dispatch"]
    assert decision.declaration["avatar"] == {"kind": "builtin", "key": "patrol-owl"}
    assert "capabilities" not in decision.declaration
    assert "template" not in decision.declaration
    assert agent.config_json == {"context": {}, "installed_from": "source-bot"}


def test_backfill_manifest_with_empty_surfaces_keeps_dispatch():
    """v1 清单显式空入口时仍保留 dispatch，避免写入不可用 Bot。"""
    agent = _agent(
        config_json={
            "context": {},
            "manifest": {"schema": "synlora-agent-manifest.v1", "surfaces": []},
        }
    )

    decision = plan_agent_backfill(agent)

    assert decision.declaration["surfaces"] == ["dispatch"]


def test_backfill_does_not_overwrite_existing_declaration_values():
    """已有声明保持原值，仅补齐缺失字段。"""
    agent = _agent(
        config_json={
            "context": {},
            "bot": {
                "schema": "synlora-bot-manifest.v2",
                "purpose": "用户写好的职责",
                "avatar": {"kind": "builtin", "key": "data-beaver"},
                "category": "data",
                "surfaces": ["dispatch"],
            },
        }
    )

    decision = plan_agent_backfill(agent)

    assert decision.added_fields == ()
    assert decision.declaration["purpose"] == "用户写好的职责"
    assert decision.declaration["avatar"] == {"kind": "builtin", "key": "data-beaver"}
    assert decision.declaration["surfaces"] == ["dispatch"]


def test_backfill_fills_only_missing_required_fields_in_partial_declaration():
    """残缺声明只补必填缺口，已有 surfaces 不被派生值覆盖。"""
    agent = _agent(
        config_json={
            "context": {},
            "bot": {"surfaces": ["dispatch"], "purpose": "保留的职责"},
        }
    )

    decision = plan_agent_backfill(agent)

    assert set(decision.added_fields) >= {"schema", "avatar", "category"}
    assert decision.declaration["purpose"] == "保留的职责"
    assert decision.declaration["surfaces"] == ["dispatch"]


def test_backfill_turns_preset_into_versioned_template():
    """预置主智能体转为只读模板基座并带版本号。"""
    agent = _agent(created_by=None, config_json={"context": {}})

    decision = plan_agent_backfill(agent)

    assert decision.declaration["template"] == {"is_template": True, "version": "1.0.0"}
    assert decision.declaration["unattended_approved"] is True


def test_backfill_preserves_installed_copy_as_independent_bot():
    """已安装副本只标来源，不因回填重新变成模板。"""
    agent = _agent(
        config_json={
            "context": {},
            "installed_from": "plane-topic-patrol",
            "market": {"status": "published", "category": "patrol"},
        }
    )

    decision = plan_agent_backfill(agent)

    assert decision.declaration["surfaces"] == ["dispatch"]
    assert "template" not in decision.declaration
    assert agent.config_json["installed_from"] == "plane-topic-patrol"
    assert agent.config_json["market"]["status"] == "published"


def test_backfill_reports_invalid_existing_declaration_without_replacing_it():
    """已有字段不合法时不覆盖，交人工处理。"""
    agent = _agent(
        config_json={
            "context": {},
            "bot": {"schema": "synlora-bot-manifest.v2", "purpose": "", "surfaces": ["dispatch"]},
        }
    )

    decision = plan_agent_backfill(agent)

    assert decision.declaration is None
    assert decision.reason_code == "existing_declaration_invalid"
