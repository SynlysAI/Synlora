"""对话式创建 Bot 的声明组装与草稿校验。"""

import pytest
from yuxi.services import bot_draft_service
from yuxi.services.bot_errors import BotError

pytestmark = pytest.mark.unit


def test_build_declaration_from_template_drops_approval_marker():
    base = {
        "schema": "synlora-bot-manifest.v2",
        "purpose": "模板职责",
        "avatar": {"kind": "builtin", "key": "review-fox"},
        "category": "review",
        "surfaces": ["dispatch", "automation"],
        "capabilities": {"roles": [], "requires_tools": ["research.read"], "result_kind": "findings"},
        "automation_defaults": {"schedule": {"every": "daily", "at": "08:00", "timezone": "Asia/Shanghai"}},
        "unattended_approved": True,
        "template": {"is_template": True, "version": "1.0.0"},
    }

    declaration, notes = bot_draft_service.build_declaration(
        {"purpose": "新的职责", "avatar": {"kind": "builtin", "key": "patrol-cat"}},
        base_declaration=base,
    )

    assert declaration["purpose"] == "新的职责"
    assert declaration["avatar"] == {"kind": "builtin", "key": "patrol-cat"}
    assert declaration["surfaces"] == ["dispatch", "automation"]
    assert declaration["capabilities"]["requires_tools"] == ["research.read"]
    assert declaration["automation_defaults"]["schedule"]["at"] == "08:00"
    assert declaration.get("unattended_approved") is not True
    assert "template" not in declaration
    assert notes == []


def test_build_declaration_strips_reserved_roles_inherited_from_template():
    """从官方模板派生时剥离保留角色，避免试跑通过但落库失败。"""
    base = {
        "schema": "synlora-bot-manifest.v2",
        "purpose": "模板职责",
        "avatar": {"kind": "builtin", "key": "patrol-owl"},
        "category": "patrol",
        "surfaces": ["dispatch"],
        "capabilities": {
            "roles": [
                "research.topic_patrol",
                "research.experiment_watch",
                "administrative.gfz_patrol",
                "administrative.query",
                "custom.role",
            ],
            "requires_tools": ["research.read"],
            "result_kind": "findings",
        },
    }

    declaration, _notes = bot_draft_service.build_declaration(
        {"purpose": "派生职责"},
        base_declaration=base,
    )

    assert declaration["capabilities"]["roles"] == ["custom.role"]


def test_build_declaration_rejects_explicit_reserved_role():
    """用户显式提交保留角色时在草稿阶段返回稳定错误码。"""
    with pytest.raises(BotError) as failure:
        bot_draft_service.build_declaration(
            {
                "purpose": "占用内置角色",
                "capabilities": {
                    "roles": ["research.topic_patrol"],
                    "requires_tools": ["research.read"],
                },
            }
        )
    assert failure.value.code == "bot_manifest_invalid"


def test_build_declaration_falls_back_for_unknown_avatar():
    declaration, notes = bot_draft_service.build_declaration(
        {
            "name": "新巡检",
            "purpose": "巡检风险",
            "category": "patrol",
            "avatar": {"kind": "builtin", "key": "not-a-real-avatar"},
        }
    )

    assert declaration["avatar"] == {"kind": "builtin", "key": "general-bot"}
    assert any("未知头像 key" in note for note in notes)


def test_build_declaration_rejects_unknown_tool_tier():
    with pytest.raises(BotError) as failure:
        bot_draft_service.build_declaration(
            {
                "name": "新巡检",
                "purpose": "巡检风险",
                "capabilities": {"requires_tools": ["not.a.tier"]},
            }
        )
    assert failure.value.code == "bot_manifest_invalid"


def test_build_declaration_accepts_administrative_read_tier():
    declaration, _notes = bot_draft_service.build_declaration(
        {
            "name": "GFZ 巡检",
            "purpose": "巡检行政项目的逾期任务",
            "category": "admin",
            "capabilities": {"requires_tools": ["administrative.read"]},
        }
    )
    assert declaration["capabilities"]["requires_tools"] == ["administrative.read"]


def test_build_declaration_allows_dispatch_only_bot_without_capabilities():
    declaration, _notes = bot_draft_service.build_declaration(
        {
            "name": "纯派发 Bot",
            "purpose": "只接收派发任务",
            "capabilities": {"requires_tools": []},
        }
    )
    assert "capabilities" not in declaration


@pytest.mark.parametrize("surfaces", [["automation"], []])
def test_build_declaration_requires_dispatch_surface(surfaces):
    """自建草稿必须保留派发入口，避免未批准自动化导致目录不发布。"""
    with pytest.raises(BotError) as failure:
        bot_draft_service.build_declaration(
            {
                "name": "无派发入口",
                "purpose": "不应创建",
                "surfaces": surfaces,
                "capabilities": {"requires_tools": ["research.read"]},
            }
        )
    assert failure.value.code == "bot_manifest_invalid"


def test_draft_apply_rejects_workspace_and_delegated_binding_fields():
    """草稿确认不能绕过原生路由的工作区边界。"""
    draft = {
        "name": "草稿",
        "purpose": "职责",
        "category": "general",
        "visibility": "workspace",
        "declaration": {
            "schema": "synlora-bot-manifest.v2",
            "purpose": "职责",
            "avatar": {"kind": "builtin", "key": "general-bot"},
            "category": "general",
            "surfaces": ["dispatch"],
        },
    }
    with pytest.raises(BotError) as visibility_failure:
        bot_draft_service._draft_apply_fields(draft, {})
    assert visibility_failure.value.code == "bot_forbidden"

    draft["visibility"] = "personal"
    with pytest.raises(BotError) as binding_failure:
        bot_draft_service._draft_apply_fields(
            draft,
            {"plane_workspace": {"workspace_id": "00000000-0000-0000-0000-000000000001"}},
        )
    assert binding_failure.value.code == "bot_forbidden"


def test_draft_rejects_name_longer_than_agent_column():
    with pytest.raises(BotError) as failure:
        import asyncio

        asyncio.run(
            bot_draft_service.create_draft(
                user=None,
                db=object(),
                payload={"name": "x" * 101, "purpose": "过长名称"},
            )
        )
    assert failure.value.code == "bot_invalid_request"


def test_slugify_keeps_stable_identifier():
    assert bot_draft_service._slugify("课题 巡检 Bot") == "bot"
    assert bot_draft_service._slugify("Data Analyst 2") == "data-analyst-2"
    assert bot_draft_service._slugify("").startswith("bot-")
