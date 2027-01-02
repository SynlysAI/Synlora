"""工作台投影的服务端展示、适用性与能力目录边界。"""

from __future__ import annotations

from yuxi.services import bot_service, bot_workbench_service
from yuxi.services.bot_capability_runtime import parse_catalog
from yuxi.storage.postgres.models_business import BotInstance
from yuxi.utils.datetime_utils import utc_now_naive


def _instance(manifest: dict, **changes) -> BotInstance:
    values = {
        "id": "11111111-1111-4111-8111-111111111111",
        "bot_slug": "projection-bot",
        "manifest_revision": "a" * 64,
        "manifest_snapshot": manifest,
        "visibility": "personal",
        "scope_key": "user:u1",
        "owner_uid": "u1",
        "team_department_ids": [],
        "team_user_uids": [],
        "team_org_unit_ids": [],
        "team_all_workspace": False,
        "team_member_uids": [],
        "scope_pending": False,
        "plane_workspace_id": None,
        "plane_workspace_key": "",
        "plane_workspace_slug": "",
        "plane_ask_scope": "",
        "plane_ask_user_ids": [],
        "status": "ACTIVE",
        "invalid_reason": "",
        "binding_error": "",
        "archived_at": None,
        "approval_mode": None,
        "memory_enabled": True,
        "look_around_enabled": False,
        "memory_upkeep_enabled": False,
        "concurrency_limit": 2,
        "daily_unattended_limit": 20,
        "display_name": "投影 Bot",
        "display_avatar": {"kind": "builtin", "key": "general-bot"},
        "revision": 1,
        "creation_request_id": "req-1",
        "creation_intent_hash": "hash",
        "last_activity_at": None,
        "created_at": utc_now_naive(),
        "updated_at": utc_now_naive(),
    }
    values.update(changes)
    return BotInstance(**values)


def _descriptor(**changes) -> dict:
    values = {
        "capability_id": "plane.report.save_draft",
        "version": "1",
        "provider": "plane",
        "protocol_version": 1,
        "title": "保存周报草稿",
        "description": "保存一份完整草稿。",
        "action_key": "report.save_draft",
        "input_schema": {"type": "object", "properties": {"body_markdown": {"type": "string"}}},
        "target_kinds": ["periodic_report"],
        "delivery_kinds": ["DOMAIN_OBJECT"],
        "required_confirmation_rules": [],
        "risk": "medium",
        "reversible": True,
        "unattended_policy": "approval_required",
        "lifecycle": "active",
        "policy_id": "plane.weekly-report.v1",
    }
    values.update(changes)
    return values


def _catalog(*descriptors: dict):
    return parse_catalog(
        {
            "schema_version": "plane-bot-capability-catalog.v1",
            "catalog_revision": "catalog-rev-1",
            "capabilities": list(descriptors or (_descriptor(),)),
        }
    )


def _project(instance: BotInstance, *, state: str = "none", catalog=None) -> dict:
    return bot_workbench_service.build_workbench_projection(
        instance,
        automation_state=state,
        requires_plane_workspace=bot_service.requires_plane_workspace(instance),
        has_plane_capabilities=bot_service.has_plane_capabilities(instance.manifest_snapshot),
        approval_mode=bot_service.effective_approval_mode(instance),
        can_manage=True,
        catalog=catalog,
        catalog_reason_code="plane_workspace_not_bound" if catalog is None else "",
    )


def test_identity_labels_come_from_manifest_vocabulary_and_unknown_roles_stay_unknown():
    """内置角色由服务端词表展示，未知或空角色不能回退成领域标签。"""
    known = _instance(
        {
            "capabilities": {
                "roles": ["research.weekly_report"],
                "requires_tools": ["research.read"],
            }
        }
    )
    payload = _project(known)
    assert payload["identity"]["roles"] == [{"key": "research.weekly_report", "label": "周报"}]
    assert payload["identity"]["tools"] == [{"key": "research.read", "label": "科研只读"}]
    assert payload["identity"]["capability_items"] == [{"key": "research.read", "label": "科研只读"}]
    assert payload["chat"]["dispatch_form"] == {"kind": "weekly_report"}
    assert payload["identity"]["requires_plane_workspace"] is True
    assert payload["identity"]["has_plane_capabilities"] is True

    unknown = _instance(
        {
            "capabilities": {
                "roles": ["custom.analyst"],
                "requires_tools": [],
            }
        }
    )
    unknown_payload = _project(unknown)
    assert unknown_payload["identity"]["roles"] == [{"key": "custom.analyst", "label": "custom.analyst"}]
    assert unknown_payload["identity"]["capability_items"] == [{"key": "custom.analyst", "label": "custom.analyst"}]
    assert unknown_payload["chat"]["dispatch_form"] is None
    assert unknown_payload["identity"]["requires_plane_workspace"] is False
    assert unknown_payload["identity"]["has_plane_capabilities"] is False

    empty = _project(_instance({"capabilities": {"roles": [], "requires_tools": []}}))
    assert empty["identity"]["capability_items"] == []
    assert empty["chat"]["dispatch_form"] is None


def test_manual_projection_omits_automation_entry_and_keeps_run_limits():
    """仅人工派发实例无自动化入口与子模块，并保留仍适用的运行限额。"""
    payload = _project(_instance({}), state="none")
    assert [entry["id"] for entry in payload["navigation"]] == [
        "conversation",
        "tasks",
        "automations",
        "memory",
        "settings",
    ]
    automation = next(entry for entry in payload["navigation"] if entry["id"] == "automations")
    assert automation["available"] is False
    assert automation["reason_code"] == "automation_not_declared"
    assert [module["id"] for module in payload["settings"]["modules"]] == [
        "profile",
        "availability",
        "capabilities",
        "automation",
        "notifications",
        "advanced",
        "lifecycle",
    ]
    assert payload["settings"]["automation"] == {
        "available": False,
        "reason_code": "automation_not_declared",
        "reason": "该 Bot 仅支持人工派发，不提供自动化。",
    }
    assert payload["settings"]["limits"]["available"] is True
    assert payload["memory"]["upkeep"]["available"] is False
    assert payload["memory"]["upkeep"]["reason_code"] == "automation_not_declared"
    assert payload["automation"]["run_block"]["reason_code"] == "automation_not_declared"


def test_notification_module_requires_plane_binding():
    """通知选择器由 Plane 拥有；未绑定实例不展示空的通知模块。"""
    unbound = _project(_instance({}))
    notification_module = next(module for module in unbound["settings"]["modules"] if module["id"] == "notifications")
    assert notification_module["available"] is False
    assert notification_module["reason_code"] == "plane_binding_required"
    assert unbound["settings"]["notifications"] == {
        "available": False,
        "reason_code": "plane_binding_required",
        "reason": "通知收件人与角色需要实例先接入 Plane 工作区。",
    }

    bound = _project(_instance({}, plane_workspace_id="workspace-1"))
    assert bound["settings"]["notifications"]["available"] is True


def test_blocked_automation_keeps_its_own_reason_for_entry_create_and_run():
    """阻塞自动化既保留入口用于查看原因，也不把原因误报成未批准。"""
    payload = _project(_instance({}), state="blocked")
    assert payload["automation"]["entry"]["available"] is True
    assert payload["automation"]["create"]["reason_code"] == "automation_blocked"
    assert payload["automation"]["run_block"]["reason_code"] == "automation_blocked"
    assert payload["automation"]["run_block"]["reason"] == "这个 Bot 的自动化在当前配置下不可用。"


def test_memory_upkeep_availability_follows_memory_and_catalog_automation_facts():
    """夜间整理适用性由服务端事实给出，不交给前端拼接状态字符串。"""
    disabled = _project(_instance({"capabilities": {"roles": [], "requires_tools": []}}, memory_enabled=False))
    assert disabled["memory"]["upkeep"]["reason_code"] == "memory_disabled"

    waiting = _project(
        _instance(
            {"capabilities": {"roles": [], "requires_tools": []}},
            memory_enabled=True,
            memory_upkeep_enabled=True,
        ),
        state="pending_approval",
    )
    assert waiting["memory"]["upkeep"]["enabled"] is True
    assert waiting["memory"]["upkeep"]["available"] is False
    assert waiting["memory"]["upkeep"]["reason_code"] == "automation_not_approved"

    approved = _project(
        _instance(
            {"capabilities": {"roles": [], "requires_tools": []}},
            memory_enabled=True,
            memory_upkeep_enabled=True,
        ),
        state="approved",
    )
    assert approved["memory"]["upkeep"]["available"] is True
    assert approved["memory"]["upkeep"]["can_change"] is True
    assert approved["automation"]["create"]["available"] is True

    archived = _project(
        _instance(
            {"capabilities": {"roles": [], "requires_tools": []}},
            memory_enabled=True,
            memory_upkeep_enabled=True,
            archived_at=utc_now_naive(),
        ),
        state="approved",
    )
    assert archived["memory"]["upkeep"]["available"] is False
    assert archived["memory"]["upkeep"]["can_change"] is False
    assert archived["memory"]["upkeep"]["reason_code"] == "bot_instance_archived"


def test_catalog_projection_uses_parsed_fields_and_keeps_unavailable_items_with_reason():
    """目录能力保留风险、可逆性、规则和生命周期，不可安装项不静默消失。"""
    catalog = _catalog(
        _descriptor(),
        _descriptor(
            capability_id="plane.report.submit",
            title="提交周报",
            action_key="report.submit",
            required_confirmation_rules=["plane.report.submit.confirmation.v1"],
            risk="high",
            reversible=False,
            unattended_policy="forbidden",
        ),
        _descriptor(
            capability_id="plane.chain_task.create",
            title="创建科研任务",
            action_key="chain_task.create",
            target_kinds=[],
            delivery_kinds=[],
            lifecycle="retired",
            policy_id="plane.chain-task.v1",
        ),
    )
    payload = _project(_instance({}), state="approved", catalog=catalog)
    projected = payload["settings"]["capabilities"]["catalog"]
    assert projected["available"] is True
    assert projected["catalog_revision"] == "catalog-rev-1"
    by_id = {item["capability_id"]: item for item in projected["items"]}
    submit = by_id["plane.report.submit"]
    assert submit["title"] == "提交周报"
    assert submit["action_key"] == "report.submit"
    assert submit["target_kinds"] == ["periodic_report"]
    assert submit["delivery_kinds"] == ["DOMAIN_OBJECT"]
    assert submit["required_confirmation_rules"] == ["plane.report.submit.confirmation.v1"]
    assert submit["risk"] == "high"
    assert submit["reversible"] is False
    assert submit["unattended_policy"] == "forbidden"
    assert submit["lifecycle"] == "active"
    assert submit["available"] is True
    assert "input_schema" not in submit

    create = by_id["plane.chain_task.create"]
    assert create["target_kinds"] == []
    assert create["delivery_kinds"] == []
    assert create["available"] is False
    assert create["reason_code"] == "capability_unavailable"
    assert create["reason"] == "能力当前不可用。"

    required = payload["settings"]["capabilities"]["confirmation"]["required"]
    assert required["available"] is True
    assert [item["capability_id"] for item in required["items"]] == ["plane.report.submit"]
    assert payload["settings"]["capabilities"]["default_target"] == {
        "available": False,
        "reason_code": "default_target_not_persisted",
        "reason": "当前没有可持久化的默认目标与交付偏好。",
    }


def test_batch_without_catalog_explains_why_capability_details_are_not_loaded():
    """批量投影不伪装空目录，明确返回未读取原因。"""
    payload = bot_workbench_service.build_workbench_projection(
        _instance({}),
        automation_state="none",
        requires_plane_workspace=False,
        has_plane_capabilities=False,
        approval_mode="default",
        can_manage=True,
        catalog=None,
        catalog_reason_code="catalog_not_loaded_for_batch",
    )
    catalog = payload["settings"]["capabilities"]["catalog"]
    assert catalog["available"] is False
    assert catalog["reason_code"] == "catalog_not_loaded_for_batch"
    assert catalog["items"] == []
    assert payload["settings"]["capabilities"]["confirmation"]["required"]["reason_code"] == (
        "catalog_not_loaded_for_batch"
    )
    assert payload["can_manage"] is True


def test_workspace_non_manager_projection_only_exposes_workspace_availability():
    """工作区非管理员仍能看到工作区绑定，但不拿到其他管理设置与能力目录。"""
    payload = bot_workbench_service.build_workbench_projection(
        _instance(
            {"capabilities": {"roles": [], "requires_tools": []}},
            visibility="workspace",
            plane_workspace_id="22222222-2222-4222-8222-222222222222",
            plane_workspace_key="ws",
            plane_workspace_slug="lab",
            plane_ask_scope="members",
        ),
        automation_state="approved",
        requires_plane_workspace=False,
        has_plane_capabilities=False,
        approval_mode="default",
        can_manage=False,
        catalog=_catalog(),
        catalog_reason_code="workspace_management_only",
    )
    assert payload["settings"]["default_module"] == "availability"
    modules = {module["id"]: module for module in payload["settings"]["modules"]}
    assert modules["availability"]["available"] is True
    for module_id in (
        "profile",
        "capabilities",
        "automation",
        "notifications",
        "advanced",
        "lifecycle",
    ):
        assert modules[module_id]["available"] is False
        assert modules[module_id]["reason_code"] == (
            "workspace_managed_access" if module_id == "lifecycle" else "workspace_management_only"
        )
    assert "capabilities" not in payload["settings"]
    assert "automation" not in payload["settings"]

    shared_team = bot_workbench_service.build_workbench_projection(
        _instance(
            {"capabilities": {"roles": [], "requires_tools": []}},
            visibility="team",
            team_department_ids=[1],
        ),
        automation_state="none",
        requires_plane_workspace=False,
        has_plane_capabilities=False,
        approval_mode="default",
        can_manage=False,
        catalog=None,
        catalog_reason_code="management_required",
    )
    team_modules = {module["id"]: module for module in shared_team["settings"]["modules"]}
    assert shared_team["settings"]["default_module"] == "availability"
    assert team_modules["availability"]["available"] is True
    assert team_modules["profile"]["available"] is False
    assert team_modules["profile"]["reason_code"] == "management_required"
    assert "capabilities" not in shared_team["settings"]
