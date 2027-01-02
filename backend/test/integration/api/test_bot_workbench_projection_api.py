"""Bot 工作台投影的真实 HTTP、可见性、管理边界与目录读取测试。"""

# ruff: noqa: F811

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from test_plane_agent_manifest_api import WORKSPACE, integration  # noqa: F401
from yuxi.services import bot_collaboration_client, plane_bot_client
from yuxi.services.bot_errors import BotError
from yuxi.storage.postgres.models_business import BotInstance, User

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


@pytest.fixture(scope="session", autouse=True)
def ensure_live_api_schema():
    """本文件使用 Agent 清单 API 的隔离 Schema。"""


@pytest.fixture(scope="session", autouse=True)
def cleanup_test_knowledge_resources():
    """本文件不创建知识库资源。"""


@pytest.fixture(scope="session", autouse=True)
def cleanup_test_sandboxes():
    """本文件不创建运行沙盒。"""


def _descriptor(**changes) -> dict:
    values = {
        "capability_id": "plane.report.save_draft",
        "version": "1",
        "provider": "plane",
        "protocol_version": 1,
        "title": "保存周报草稿",
        "description": "保存一份完整草稿。",
        "action_key": "report.save_draft",
        "input_schema": {
            "type": "object",
            "properties": {"body_markdown": {"type": "string"}},
            "secret": "input-schema-secret",
        },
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


def _catalog_payload() -> dict:
    return {
        "schema_version": "plane-bot-capability-catalog.v1",
        "catalog_revision": "catalog-real-1",
        "capabilities": [
            _descriptor(),
            _descriptor(
                capability_id="plane.chain_task.create",
                title="创建科研任务",
                action_key="chain_task.create",
                target_kinds=[],
                delivery_kinds=[],
                policy_id="plane.chain-task.v1",
            ),
            _descriptor(
                capability_id="plane.chain_task.complete",
                title="完成科研任务",
                action_key="chain_task.complete",
                target_kinds=["chain_task"],
                policy_id="plane.chain-task.v1",
            ),
            _descriptor(
                capability_id="plane.chain_task.cancel",
                title="取消科研任务",
                action_key="chain_task.cancel",
                target_kinds=["chain_task"],
                required_confirmation_rules=["plane.chain_task.cancel.confirmation.v1"],
                risk="high",
                reversible=False,
                unattended_policy="forbidden",
                policy_id="plane.chain-task.v1",
            ),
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
                capability_id="plane.example.retired",
                title="示例不可用能力",
                action_key="example.retired",
                target_kinds=[],
                delivery_kinds=[],
                lifecycle="retired",
                policy_id="plane.example.v1",
            ),
        ],
    }


async def _add_instance(
    integration,
    *,
    owner: User,
    manifest: dict | None = None,
    plane_workspace_id: str | None = None,
    memory_enabled: bool = True,
    memory_upkeep_enabled: bool = False,
) -> str:
    instance_id = str(uuid.uuid4())
    async with integration.db() as db:
        db.add(
            BotInstance(
                id=instance_id,
                bot_slug=f"projection-{uuid.uuid4().hex[:12]}",
                manifest_revision="b" * 64,
                manifest_snapshot=manifest
                or {
                    "capabilities": {
                        "roles": ["research.weekly_report", "custom.analyst"],
                        "requires_tools": ["research.read"],
                    },
                    "system_prompt": "SECRET-PROMPT",
                    "service_token": "secret-token",
                    "host_path": "/home/private/workspace",
                },
                visibility="personal",
                scope_key=f"user:{owner.uid}:{instance_id}",
                owner_uid=str(owner.uid),
                plane_workspace_id=plane_workspace_id,
                plane_workspace_key=plane_workspace_id or "",
                plane_workspace_slug="lab" if plane_workspace_id else "",
                plane_ask_scope="members" if plane_workspace_id else "",
                status="ACTIVE",
                approval_mode="default",
                memory_enabled=memory_enabled,
                memory_upkeep_enabled=memory_upkeep_enabled,
                notification_config={"recipients": {"mode": "owner", "cookie": "cookie-secret"}},
                creation_request_id=f"projection-create-{uuid.uuid4().hex}",
                creation_intent_hash="intent",
            )
        )
        await db.commit()
    return instance_id


async def _user(integration, uid: str) -> User:
    async with integration.db() as db:
        return await db.scalar(select(User).where(User.uid == uid))


async def test_single_projection_projects_catalog_and_redacts_internal_values(integration, monkeypatch):
    """单实例投影保留目录字段与稳定原因，不输出提示词、凭据、路径或输入 Schema。"""
    member = await _user(integration, "manifest-member")
    instance_id = await _add_instance(
        integration,
        owner=member,
        plane_workspace_id=WORKSPACE,
    )
    fake_calls = 0

    async def fake_fetch_catalog(db, *, user, workspace_id):
        nonlocal fake_calls
        fake_calls += 1
        assert str(workspace_id) == WORKSPACE
        return _catalog_payload()

    monkeypatch.setattr(bot_collaboration_client, "fetch_catalog", fake_fetch_catalog)
    response = await integration.client.get(
        "/api/bots/workbench-projection",
        headers=integration.member,
        params={"instance_id": instance_id},
    )
    assert response.status_code == 200, response.text
    assert fake_calls == 1
    payload = response.json()["projections"][0]
    assert payload["instance_id"] == instance_id
    assert payload["identity"]["roles"] == [
        {"key": "research.weekly_report", "label": "周报"},
        {"key": "custom.analyst", "label": "custom.analyst"},
    ]
    assert payload["identity"]["capability_items"] == [{"key": "research.read", "label": "科研只读"}]
    assert payload["navigation"] == [
        {"id": "conversation", "label": "对话", "available": True, "reason_code": "", "reason": ""},
        {"id": "tasks", "label": "任务", "available": True, "reason_code": "", "reason": ""},
        {
            "id": "automations",
            "label": "自动化",
            "available": False,
            "reason_code": "automation_not_declared",
            "reason": "该 Bot 仅支持人工派发，不提供自动化。",
        },
        {"id": "memory", "label": "记忆与资料", "available": True, "reason_code": "", "reason": ""},
        {"id": "settings", "label": "设置", "available": True, "reason_code": "", "reason": ""},
    ]
    assert [module["id"] for module in payload["settings"]["modules"]] == [
        "profile",
        "availability",
        "capabilities",
        "automation",
        "notifications",
        "advanced",
        "lifecycle",
    ]
    assert payload["settings"]["automation"]["available"] is False
    assert payload["settings"]["automation"]["reason_code"] == "automation_not_declared"
    assert payload["settings"]["limits"]["available"] is True
    assert payload["memory"]["upkeep"]["reason_code"] == "automation_not_declared"
    catalog = payload["settings"]["capabilities"]["catalog"]
    assert catalog["available"] is True
    assert catalog["reason_code"] == ""
    by_id = {item["capability_id"]: item for item in catalog["items"]}
    assert {
        "plane.report.save_draft",
        "plane.report.submit",
        "plane.chain_task.create",
        "plane.chain_task.complete",
        "plane.chain_task.cancel",
    } <= set(by_id)
    draft = by_id["plane.report.save_draft"]
    assert draft["title"] == "保存周报草稿"
    assert draft["target_kinds"] == ["periodic_report"]
    assert draft["required_confirmation_rules"] == []
    assert by_id["plane.chain_task.create"]["target_kinds"] == []
    submit = by_id["plane.report.submit"]
    assert submit["required_confirmation_rules"] == ["plane.report.submit.confirmation.v1"]
    assert submit["risk"] == "high"
    assert submit["reversible"] is False
    assert submit["unattended_policy"] == "forbidden"
    assert submit["available"] is True
    complete = by_id["plane.chain_task.complete"]
    assert complete["title"] == "完成科研任务"
    assert complete["target_kinds"] == ["chain_task"]
    assert complete["available"] is True
    cancel = by_id["plane.chain_task.cancel"]
    assert cancel["title"] == "取消科研任务"
    assert cancel["required_confirmation_rules"] == ["plane.chain_task.cancel.confirmation.v1"]
    assert cancel["risk"] == "high"
    assert cancel["reversible"] is False
    assert cancel["available"] is True
    retired = by_id["plane.example.retired"]
    assert retired["available"] is False
    assert retired["reason_code"] == "capability_unavailable"
    required_ids = {
        item["capability_id"] for item in payload["settings"]["capabilities"]["confirmation"]["required"]["items"]
    }
    assert required_ids == {"plane.report.submit", "plane.chain_task.cancel"}
    assert payload["settings"]["capabilities"]["default_target"]["reason_code"] == "default_target_not_persisted"
    serialized = response.text
    for forbidden in (
        "SECRET-PROMPT",
        "secret-token",
        "/home/private/workspace",
        "cookie-secret",
        "input-schema-secret",
        '"input_schema"',
    ):
        assert forbidden not in serialized


async def test_catalog_unavailability_keeps_settings_projection_structured(integration, monkeypatch):
    """Plane 目录不可达时设置仍返回稳定原因，不把空列表伪装成没有能力。"""
    member = await _user(integration, "manifest-member")
    instance_id = await _add_instance(
        integration,
        owner=member,
        plane_workspace_id=WORKSPACE,
    )

    async def fail_fetch_catalog(db, *, user, workspace_id):
        raise BotError("plane_unavailable", "Plane 暂时不可达")

    monkeypatch.setattr(bot_collaboration_client, "fetch_catalog", fail_fetch_catalog)
    response = await integration.client.get(
        "/api/bots/workbench-projection",
        headers=integration.member,
        params={"instance_id": instance_id},
    )
    assert response.status_code == 200, response.text
    projection = response.json()["projections"][0]
    catalog = projection["settings"]["capabilities"]["catalog"]
    assert catalog == {
        "available": False,
        "reason_code": "catalog_unavailable",
        "reason": "能力目录暂时无法读取。",
        "catalog_revision": "",
        "items": [],
    }
    assert projection["settings"]["modules"][2]["id"] == "capabilities"
    assert projection["settings"]["default_module"] == "profile"


async def test_batch_projection_filters_visibility_bounds_requests_and_avoids_catalog_io(integration, monkeypatch):
    """批量投影只返回调用者可见实例、保留请求顺序、限制上限且不读取外部目录。"""
    member = await _user(integration, "manifest-member")
    admin = await _user(integration, "manifest-admin")
    visible_id = await _add_instance(integration, owner=member)
    hidden_id = await _add_instance(integration, owner=admin)
    fake_calls = 0

    async def fake_fetch_catalog(db, *, user, workspace_id):
        nonlocal fake_calls
        fake_calls += 1
        return _catalog_payload()

    monkeypatch.setattr(bot_collaboration_client, "fetch_catalog", fake_fetch_catalog)
    response = await integration.client.get(
        "/api/bots/workbench-projection",
        headers=integration.member,
        params={"instance_ids": f"{visible_id},{hidden_id}"},
    )
    assert response.status_code == 200, response.text
    projections = response.json()["projections"]
    assert [item["instance_id"] for item in projections] == [visible_id]
    assert projections[0]["settings"]["capabilities"]["catalog"]["reason_code"] == ("catalog_not_loaded_for_batch")
    assert fake_calls == 0

    invisible = await integration.client.get(
        "/api/bots/workbench-projection",
        headers=integration.member,
        params={"instance_id": hidden_id},
    )
    assert invisible.status_code == 404
    assert invisible.json()["code"] == "bot_instance_not_found"

    too_many = await integration.client.get(
        "/api/bots/workbench-projection",
        headers=integration.member,
        params={"instance_ids": ",".join(str(uuid.uuid4()) for _ in range(101))},
    )
    assert too_many.status_code == 422
    assert too_many.json()["code"] == "bot_invalid_request"


async def test_manage_projection_fails_closed_for_non_manager(integration):
    """管理投影保留管理越权错误，可见投影仍按不可见语义拒绝其他成员。"""
    member = await _user(integration, "manifest-member")
    instance_id = await _add_instance(integration, owner=member)

    managed = await integration.client.get(
        "/api/bots/workbench-projection",
        headers=integration.member,
        params={"instance_id": instance_id, "manage": "true"},
    )
    assert managed.status_code == 200, managed.text
    assert managed.json()["projections"][0]["can_manage"] is True

    forbidden = await integration.client.get(
        "/api/bots/workbench-projection",
        headers=integration.admin,
        params={"instance_id": instance_id, "manage": "true"},
    )
    assert forbidden.status_code == 403
    assert forbidden.json()["code"] == "bot_forbidden"

    invisible = await integration.client.get(
        "/api/bots/workbench-projection",
        headers=integration.admin,
        params={"instance_id": instance_id},
    )
    assert invisible.status_code == 404
    assert invisible.json()["code"] == "bot_instance_not_found"


async def test_workspace_non_manager_projection_returns_only_workspace_availability(integration, monkeypatch):
    """工作区非管理员只拿到工作区可用性，不读取或返回能力目录和其他设置字段。"""
    member = await _user(integration, "manifest-member")
    instance_id = await _add_instance(
        integration,
        owner=member,
        plane_workspace_id=WORKSPACE,
    )
    async with integration.db() as db:
        instance = await db.get(BotInstance, instance_id)
        instance.visibility = "workspace"
        await db.commit()

    async def fake_authorize_ask(db, *, user, workspace_id, instance_ids):
        return {"allowed": [{"instance_id": instance_id}]}

    async def fail_fetch_catalog(*args, **kwargs):
        raise AssertionError("工作区非管理员不应读取能力目录")

    monkeypatch.setattr(plane_bot_client, "authorize_ask", fake_authorize_ask)
    monkeypatch.setattr(bot_collaboration_client, "fetch_catalog", fail_fetch_catalog)
    response = await integration.client.get(
        "/api/bots/workbench-projection",
        headers=integration.member,
        params={"instance_id": instance_id},
    )
    assert response.status_code == 200, response.text
    projection = response.json()["projections"][0]
    assert projection["can_manage"] is False
    assert projection["settings"]["default_module"] == "availability"
    modules = {module["id"]: module for module in projection["settings"]["modules"]}
    assert modules["availability"]["available"] is True
    assert modules["capabilities"]["available"] is False
    assert modules["capabilities"]["reason_code"] == "workspace_management_only"
    assert "capabilities" not in projection["settings"]


async def test_template_directory_returns_server_owned_tool_tier_labels(integration):
    """创建对话框从目录读取工具档位展示名，不在前端维护第二份中文映射。"""
    response = await integration.client.get("/api/bots/templates", headers=integration.member)
    assert response.status_code == 200, response.text
    assert response.json()["tool_tiers"] == [
        {"key": "research.read", "label": "科研只读"},
        {"key": "research.experiment_read", "label": "实验只读"},
        {"key": "administrative.read", "label": "行政只读"},
        {"key": "workspace.read", "label": "工作区只读"},
        {"key": "workspace.propose", "label": "工作区写提案"},
        {"key": "research.propose", "label": "科研写提案"},
    ]
