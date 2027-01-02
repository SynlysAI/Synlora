"""Bot 通知配置的解析、合并与协议序列化。"""

from __future__ import annotations

import pytest
from yuxi.agents.bot_manifest import (
    BotDeclarationError,
    parse_bot_declaration,
    parse_notification_config,
)
from yuxi.services import bot_service
from yuxi.services.bot_errors import BotError
from yuxi.storage.postgres.models_business import BotInstance
from yuxi.utils.datetime_utils import utc_now_naive

pytestmark = pytest.mark.unit


def _instance(**changes) -> BotInstance:
    values = {
        "id": "11111111-1111-1111-1111-111111111111",
        "bot_slug": "plane-alert-judge",
        "manifest_revision": "rev",
        "manifest_snapshot": {},
        "visibility": "personal",
        "scope_key": "user:u1",
        "owner_uid": "u1",
        "team_department_ids": [],
        "team_user_uids": [],
        "plane_workspace_id": None,
        "plane_workspace_key": "",
        "plane_workspace_slug": "",
        "plane_ask_scope": "",
        "plane_ask_user_ids": [],
        "status": "ACTIVE",
        "invalid_reason": "",
        "approval_mode": None,
        "memory_enabled": False,
        "look_around_enabled": False,
        "memory_upkeep_enabled": False,
        "concurrency_limit": 2,
        "daily_unattended_limit": 20,
        "display_name": "科研链预警判定",
        "display_avatar": {},
        "notification_config": {},
        "revision": 1,
        "creation_request_id": "req-1",
        "creation_intent_hash": "hash",
        "last_activity_at": None,
        "created_at": utc_now_naive(),
        "updated_at": utc_now_naive(),
    }
    values.update(changes)
    return BotInstance(**values)


def test_parse_notification_config_keeps_explicit_fields_only():
    """部分覆盖只回传显式设置的字段；渠道配置不再由 Synlora 写入。"""
    parsed = parse_notification_config({"limits": {"daily_cap": 3}})

    assert parsed == {"limits": {"daily_cap": 3}}
    with pytest.raises(BotDeclarationError):
        parse_notification_config({"channels": {"email": True}})


def test_parse_notification_config_accepts_empty_and_rejects_bad_shapes():
    """空对象表示沿用默认值；非对象与不合法组合被拒绝。"""
    assert parse_notification_config({}) == {}
    assert parse_notification_config(None) == {}
    with pytest.raises(BotDeclarationError):
        parse_notification_config("nope")
    with pytest.raises(BotDeclarationError):
        parse_notification_config({"recipients": {"mode": "roles"}})
    with pytest.raises(BotDeclarationError):
        parse_notification_config({"recipients": {"mode": "owner", "roles": ["mentor"]}})
    with pytest.raises(BotDeclarationError):
        parse_notification_config({"escalation": {"mode": "roles"}})
    with pytest.raises(BotDeclarationError):
        parse_notification_config({"escalation": {"mode": "owner", "roles": ["main_pi"]}})
    with pytest.raises(BotDeclarationError):
        parse_notification_config({"limits": {"daily_cap": 101}})


def test_instance_notification_accepts_named_users_without_expanding_declaration_defaults():
    """实例覆盖可保存具体成员；声明默认词表仍只允许启用者、可问范围与角色。"""
    user_id = "11111111-1111-4111-8111-111111111111"
    parsed = parse_notification_config(
        {
            "recipients": {
                "mode": "users",
                "user_ids": [user_id.upper()],
                "include_owner": False,
            }
        }
    )

    assert parsed == {
        "recipients": {
            "mode": "users",
            "user_ids": [user_id],
            "include_owner": False,
        }
    }
    with pytest.raises(BotDeclarationError):
        parse_notification_config(
            {
                "recipients": {
                    "mode": "users",
                    "user_ids": ["not-a-uuid"],
                }
            }
        )
    with pytest.raises(BotDeclarationError):
        parse_notification_config({"recipients": {"mode": "owner", "user_ids": [user_id]}})
    with pytest.raises(BotDeclarationError):
        parse_notification_config(
            {
                "recipients": {
                    "mode": "users",
                    "user_ids": [user_id, user_id.upper()],
                }
            }
        )
    with pytest.raises(BotDeclarationError):
        parse_bot_declaration(
            {
                "schema": "synlora-bot-manifest.v2",
                "purpose": "测试声明默认值",
                "avatar": {"kind": "builtin", "key": "general-bot"},
                "category": "general",
                "notification_defaults": {
                    "recipients": {
                        "mode": "users",
                        "user_ids": [user_id],
                    }
                },
            }
        )


def test_validate_notification_wraps_declaration_error_as_bot_error():
    """用例层把声明错误收敛为 ``bot_invalid_request``，合法覆盖原样返回。"""
    with pytest.raises(BotError) as excinfo:
        bot_service._validate_notification({"recipients": {"mode": "roles"}})

    assert excinfo.value.code == "bot_invalid_request"
    with pytest.raises(BotError) as channel_error:
        bot_service._validate_notification({"channels": {"email": True}})
    assert channel_error.value.code == "bot_invalid_request"


def test_notification_config_merges_declaration_defaults_and_instance_overrides():
    """实例覆盖逐节合并声明默认值；未覆盖的节保留默认值。"""
    instance = _instance(
        manifest_snapshot={
            "notification_defaults": {
                "recipients": {"mode": "roles", "roles": ["mentor", "main_pi"], "include_owner": True},
                "escalation": {"enabled": True, "after_hours": 24, "mode": "roles", "roles": ["main_pi"]},
                "limits": {"daily_cap": 5, "cooldown_hours": 24},
            }
        },
        notification_config={"limits": {"daily_cap": 2}},
    )

    merged = bot_service.effective_notification_config(instance)

    assert merged["recipients"] == {"mode": "roles", "roles": ["mentor", "main_pi"], "include_owner": True}
    assert merged["escalation"]["after_hours"] == 24
    assert merged["limits"] == {"daily_cap": 2, "cooldown_hours": 24}
    assert "channels" not in merged


def test_mode_override_replaces_declaration_selector_instead_of_creating_invalid_mix():
    """声明默认角色与实例 users 覆盖合并后只保留 users 字段，绑定载荷可直接被 Plane 接受。"""
    user_id = "11111111-1111-4111-8111-111111111111"
    instance = _instance(
        manifest_snapshot={
            "notification_defaults": {
                "recipients": {
                    "mode": "roles",
                    "roles": ["mentor", "main_pi"],
                    "include_owner": True,
                },
                "escalation": {
                    "enabled": True,
                    "after_hours": 24,
                    "mode": "roles",
                    "roles": ["main_pi"],
                },
            }
        },
        notification_config={
            "recipients": {
                "mode": "users",
                "user_ids": [user_id],
                "include_owner": False,
            },
            "escalation": {"mode": "owner"},
        },
    )

    merged = bot_service.effective_notification_config(instance)
    bind_notification = bot_service.bind_payload(instance)["notification"]

    assert merged["recipients"] == {
        "mode": "users",
        "user_ids": [user_id],
        "include_owner": False,
    }
    assert "roles" not in merged["recipients"]
    assert merged["escalation"] == {
        "enabled": True,
        "after_hours": 24,
        "mode": "owner",
    }
    assert bind_notification == merged


def test_patch_mode_switch_drops_previous_selector_fields():
    """从 roles 切到 users 的增量补丁不把旧 roles 留给下一次 Plane 绑定。"""
    user_id = "11111111-1111-4111-8111-111111111111"
    merged = bot_service._merge_notification_overrides(
        {"recipients": {"mode": "roles", "roles": ["mentor"]}},
        {"recipients": {"mode": "users", "user_ids": [user_id]}},
    )

    assert merged["recipients"] == {"mode": "users", "user_ids": [user_id]}


def test_serialize_instance_and_bind_payload_include_notification():
    """有配置时实例序列化与绑定请求都带 notification；无配置时省略。"""
    instance = _instance(
        manifest_snapshot={"notification_defaults": {"limits": {"daily_cap": 5}}},
        notification_config={"recipients": {"mode": "owner"}, "channels": {"email": True}},
    )

    payload = bot_service.serialize_instance(instance)
    bind_payload = bot_service.bind_payload(instance)

    assert "channels" not in payload["notification"]
    assert payload["notification"]["recipients"] == {"mode": "owner"}
    assert payload["notification"]["limits"] == {"daily_cap": 5}
    assert bind_payload["notification"] == payload["notification"]

    empty = _instance()
    assert "notification" not in bot_service.serialize_instance(empty)
    assert "notification" not in bot_service.bind_payload(empty)


def test_serialize_instance_keeps_existing_user_selector_contract_fields():
    """具体成员配置继续按既有 ``bot-instance.v1`` 形状序列化。"""
    user_id = "11111111-1111-4111-8111-111111111111"
    instance = _instance(
        notification_config={
            "recipients": {
                "mode": "users",
                "user_ids": [user_id],
                "include_owner": False,
            }
        }
    )

    payload = bot_service.serialize_instance(instance)

    assert payload["notification"]["recipients"] == {
        "mode": "users",
        "user_ids": [user_id],
        "include_owner": False,
    }
