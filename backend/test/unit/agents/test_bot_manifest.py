"""Bot 声明 v2 的校验、目录发布与 v1 派生。"""

from __future__ import annotations

import pytest
from yuxi.agents.bot_manifest import (
    AUTOMATION_STATE_APPROVED,
    AUTOMATION_STATE_BLOCKED,
    AUTOMATION_STATE_NONE,
    AUTOMATION_STATE_PENDING,
    BotDeclarationError,
    declaration_revision,
    derive_v1_manifest,
    parse_bot_declaration,
    publish_declaration,
)
from yuxi.agents.manifest import parse_agent_manifest

pytestmark = pytest.mark.unit


def _declaration(**changes) -> dict:
    payload = {
        "schema": "synlora-bot-manifest.v2",
        "purpose": "巡检回看窗口内有事件的研究链。",
        "avatar": {"kind": "builtin", "key": "patrol-owl"},
        "category": "patrol",
        "surfaces": ["dispatch", "automation"],
        "capabilities": {
            "roles": ["research.topic_patrol"],
            "requires_tools": ["research.read"],
            "result_kind": "findings",
        },
        "automation_defaults": {
            "schedule": {"every": "daily", "at": "08:00", "timezone": "Asia/Shanghai"},
            "events": ["research_chain.task_updated"],
        },
        "unattended_approved": True,
        "template": {"is_template": True, "version": "1.0.0"},
        "memory": {"enabled": True},
    }
    payload.update(changes)
    return payload


def test_valid_declaration_parses_and_keeps_approval_flag():
    declaration = parse_bot_declaration(_declaration())

    assert declaration.purpose == "巡检回看窗口内有事件的研究链。"
    assert declaration.unattended_approved is True
    assert declaration.persisted()["unattended_approved"] is True


@pytest.mark.parametrize(
    "changes, reason",
    [
        pytest.param({"unknown_field": 1}, "unknown_field", id="unknown-field"),
        pytest.param({"purpose": None}, "null", id="null-purpose"),
        pytest.param({"purpose": "   "}, "空白", id="blank-purpose"),
        pytest.param({"purpose": "x" * 201}, "200", id="too-long-purpose"),
        pytest.param({"avatar": {"kind": "builtin", "key": "nope"}}, "未知头像", id="unknown-avatar"),
        pytest.param({"avatar": {"kind": "upload", "url": "ftp://x/y.png"}}, "http", id="bad-upload-url"),
        pytest.param({"category": "unknown"}, "category", id="unknown-category"),
        pytest.param({"surfaces": ["dispatch", "dispatch"]}, "重复", id="duplicate-surface"),
        pytest.param(
            {"surfaces": ["automation"], "capabilities": None}, "capabilities", id="automation-without-capabilities"
        ),
        pytest.param(
            {"capabilities": {"requires_tools": ["research.unknown"]}},
            "未登记的工具档位",
            id="unknown-tier",
        ),
        pytest.param(
            {"capabilities": {"requires_tools": ["research.read", "research.read"]}},
            "重复",
            id="duplicate-tier",
        ),
        pytest.param(
            {"automation_defaults": {"events": ["research_chain.unknown"]}},
            "未知事件键",
            id="unknown-event",
        ),
        pytest.param(
            {"automation_defaults": {"schedule": {"every": "weekly"}}},
            "weekdays",
            id="weekly-without-weekdays",
        ),
        pytest.param(
            {"automation_defaults": {"schedule": {"every": "daily", "weekdays": [1]}}},
            "weekdays",
            id="weekdays-without-weekly",
        ),
        pytest.param(
            {"automation_defaults": {"schedule": {"every": "daily", "timezone": "localtime"}}},
            "IANA",
            id="bad-timezone",
        ),
        pytest.param(
            {"automation_defaults": {"schedule": {"every": "workdays", "at": "08:00", "times": ["08:00", "08:00"]}}},
            "不得重复",
            id="duplicate-times",
        ),
        pytest.param(
            {"automation_defaults": {"schedule": {"every": "workdays", "at": "08:00", "times": ["09:00", "12:00"]}}},
            "最早",
            id="times-at-not-earliest",
        ),
        pytest.param(
            {
                "automation_defaults": {
                    "schedule": {
                        "every": "daily",
                        "at": "00:00",
                        "times": [f"{hour:02d}:00" for hour in range(24)] + ["23:59"],
                    }
                }
            },
            "1 到 24",
            id="too-many-times",
        ),
        pytest.param(
            {"automation_defaults": {"schedule": {"every": "hourly", "at": "08:00", "times": ["08:00"]}}},
            "每小时",
            id="hourly-with-times",
        ),
        pytest.param({"approval": "sometimes"}, "approval", id="bad-approval"),
        pytest.param({"template": {"is_template": True, "version": "v1"}}, "version", id="bad-semver"),
    ],
)
def test_invalid_declarations_are_rejected(changes, reason):
    with pytest.raises(BotDeclarationError) as excinfo:
        parse_bot_declaration(_declaration(**changes))
    assert reason in str(excinfo.value)


def test_declaration_size_is_bounded():
    with pytest.raises(BotDeclarationError):
        parse_bot_declaration(
            _declaration(purpose="x" * 200, entry_hints=[{"page_kinds": ["p" * 20000], "label": "l"}])
        )


def test_revision_is_stable_and_order_independent():
    first = declaration_revision(_declaration())
    reordered = declaration_revision({key: _declaration()[key] for key in reversed(list(_declaration()))})

    assert first == reordered
    assert declaration_revision(_declaration(purpose="别的职责")) != first


def test_publish_drops_automation_when_not_approved_or_not_compliant():
    declaration = parse_bot_declaration(_declaration(unattended_approved=False))

    published, state = publish_declaration(declaration, is_preset=False, compliant=True)
    assert state == AUTOMATION_STATE_PENDING
    assert published["surfaces"] == ["dispatch"]
    assert "unattended_approved" not in published

    approved = parse_bot_declaration(_declaration())
    published, state = publish_declaration(approved, is_preset=False, compliant=False)
    assert state == AUTOMATION_STATE_BLOCKED
    assert published["surfaces"] == ["dispatch"]

    published, state = publish_declaration(approved, is_preset=True, compliant=True)
    assert state == AUTOMATION_STATE_APPROVED
    assert published["surfaces"] == ["dispatch", "automation"]


def test_publish_without_automation_reports_none():
    payload = _declaration(surfaces=["dispatch"])
    payload.pop("capabilities")
    payload.pop("automation_defaults")
    declaration = parse_bot_declaration(payload)
    published, state = publish_declaration(declaration, is_preset=False, compliant=True)

    assert state == AUTOMATION_STATE_NONE
    assert published["surfaces"] == ["dispatch"]


def test_v1_derivation_matches_contract_table():
    declaration = parse_bot_declaration(_declaration())
    manifest = parse_agent_manifest(derive_v1_manifest(declaration)).model_dump(
        mode="json", by_alias=True, exclude_none=True
    )

    assert manifest["surfaces"] == ["chat", "schedule"]
    assert manifest["task"] == {
        "roles": ["research.topic_patrol"],
        "requires_tools": ["research.read"],
        "result_kind": "findings",
    }
    assert manifest["schedule"]["default"] == {"every": "daily", "at": "08:00", "timezone": "Asia/Shanghai"}


def test_v1_derivation_drops_unrepresentable_and_unapproved_automation():
    workdays = parse_bot_declaration(
        _declaration(automation_defaults={"schedule": {"every": "workdays", "at": "09:00"}})
    )
    manifest = parse_agent_manifest(derive_v1_manifest(workdays)).model_dump(
        mode="json", by_alias=True, exclude_none=True
    )
    assert manifest["surfaces"] == ["chat"]
    assert "task" not in manifest
    assert "schedule" not in manifest

    multi_time = parse_bot_declaration(
        _declaration(
            automation_defaults={
                "schedule": {
                    "every": "daily",
                    "at": "08:00",
                    "times": ["08:00", "12:00"],
                }
            }
        )
    )
    manifest = parse_agent_manifest(derive_v1_manifest(multi_time)).model_dump(
        mode="json", by_alias=True, exclude_none=True
    )
    assert manifest["surfaces"] == ["chat"]
    assert "schedule" not in manifest

    unapproved = parse_bot_declaration(_declaration(unattended_approved=False))
    manifest = parse_agent_manifest(derive_v1_manifest(unapproved, automation_allowed=False)).model_dump(
        mode="json", by_alias=True, exclude_none=True
    )
    assert manifest["surfaces"] == ["chat"]
    assert "task" not in manifest


def test_weekly_single_weekday_maps_to_v1():
    weekly = parse_bot_declaration(
        _declaration(automation_defaults={"schedule": {"every": "weekly", "at": "09:00", "weekdays": [1]}})
    )
    manifest = parse_agent_manifest(derive_v1_manifest(weekly)).model_dump(
        mode="json", by_alias=True, exclude_none=True
    )

    assert manifest["schedule"]["default"] == {
        "every": "weekly",
        "at": "09:00",
        "timezone": "Asia/Shanghai",
        "weekday": 1,
    }
