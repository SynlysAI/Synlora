"""任务简报表单的真实 HTTP、可见性、管理边界与只读解析测试。"""

# ruff: noqa: F811

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import func, select

from test_plane_agent_manifest_api import WORKSPACE, integration  # noqa: F401
from yuxi.services import bot_collaboration_client
from yuxi.storage.postgres.models_business import (
    BotAutomation,
    BotInstance,
    BotItem,
    BotThread,
    User,
)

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
        "title": "保存报告草稿",
        "description": "保存一份完整草稿。",
        "action_key": "report.save_draft",
        "input_schema": {
            "type": "object",
            "additionalProperties": False,
            "required": ["body_markdown"],
            "properties": {
                "body_markdown": {
                    "type": "string",
                    "title": "正文",
                    "minLength": 1,
                    "maxLength": 50000,
                }
            },
            "secret": "raw-schema-secret",
        },
        "target_kinds": ["periodic_report"],
        "delivery_kinds": ["DOMAIN_OBJECT"],
        "required_confirmation_rules": [],
        "risk": "medium",
        "reversible": True,
        "unattended_policy": "approval_required",
        "lifecycle": "active",
        "policy_id": "plane.report.v1",
    }
    values.update(changes)
    return values


def _catalog_payload() -> dict:
    return {
        "schema_version": "plane-bot-capability-catalog.v1",
        "catalog_revision": "catalog-form-real-1",
        "capabilities": [
            _descriptor(),
            _descriptor(
                capability_id="plane.chain_task.create",
                title="创建任务",
                action_key="chain_task.create",
                target_kinds=["research_chain"],
                policy_id="plane.chain-task.v1",
            ),
            _descriptor(
                capability_id="plane.report.submit",
                title="提交报告",
                action_key="report.submit",
                required_confirmation_rules=["plane.report.submit.confirmation.v1"],
                risk="high",
                reversible=False,
                unattended_policy="forbidden",
                policy_id="plane.report.v1",
            ),
            _descriptor(
                capability_id="plane.example.retired",
                title="已停用能力",
                action_key="example.retired",
                target_kinds=[],
                delivery_kinds=[],
                lifecycle="retired",
                policy_id="plane.example.v1",
            ),
        ],
    }


def _target_ref(version: str = "report-v1") -> dict:
    return {
        "provider": "plane",
        "kind": "periodic_report",
        "object_id": "33333333-3333-4333-8333-333333333333",
        "version": version,
    }


def _delivery_ref(version: str = "report-v1") -> dict:
    return {
        "provider": "plane",
        "kind": "DOMAIN_OBJECT",
        "object_id": _target_ref()["object_id"],
        "version": version,
    }


async def _add_instance(
    integration,
    *,
    owner: User,
    plane_workspace_id: str | None = WORKSPACE,
    params_schema: dict | None = None,
) -> str:
    instance_id = str(uuid.uuid4())
    defaults = {"params_schema": params_schema} if params_schema is not None else {}
    async with integration.db() as db:
        db.add(
            BotInstance(
                id=instance_id,
                bot_slug=f"brief-form-{uuid.uuid4().hex[:12]}",
                manifest_revision="c" * 64,
                manifest_snapshot={
                    "capabilities": {"roles": [], "requires_tools": []},
                    "automation_defaults": defaults,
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
                memory_enabled=True,
                creation_request_id=f"brief-form-create-{uuid.uuid4().hex}",
                creation_intent_hash="intent",
            )
        )
        await db.commit()
    return instance_id


async def _add_automation(
    integration,
    *,
    instance_id: str,
    task_brief: dict | None = None,
    declared_capabilities: list[dict] | None = None,
    params: dict | None = None,
) -> str:
    automation_id = str(uuid.uuid4())
    async with integration.db() as db:
        db.add(
            BotAutomation(
                id=automation_id,
                instance_id=instance_id,
                kind="SCHEDULE",
                schedule={"every": "daily", "at": "08:00", "timezone": "Asia/Shanghai"},
                params=params or {},
                events=[],
                enabled=True,
                revision=1,
                creation_request_id=f"brief-form-automation-{uuid.uuid4().hex}",
                last_intent_hash="",
                task_brief=task_brief,
                declared_capabilities=declared_capabilities or [],
            )
        )
        await db.commit()
    return automation_id


async def _user(integration, uid: str) -> User:
    async with integration.db() as db:
        return await db.scalar(select(User).where(User.uid == uid))


def _install_fake_plane(monkeypatch, *, target_version: str = "report-v1") -> None:
    target = _target_ref(target_version)
    delivery = _delivery_ref(target_version)

    async def fake_fetch_catalog(_db, *, user, workspace_id):
        assert str(workspace_id) == WORKSPACE
        return _catalog_payload()

    async def fake_resolve_scope(_db, *, user, workspace_id, payload):
        return {
            "provider": "plane",
            "relation_modes": payload.get("relation_modes") or ["responsible", "mentor"],
            "objects": [
                {
                    **target,
                    "reasons": ["responsible"],
                    "valid_until": None,
                }
            ],
            "truncated": False,
            "next_cursor": None,
        }

    async def fake_resolve_target(_db, *, user, workspace_id, payload):
        return {
            "status": "resolved",
            "kind": payload["kind"],
            "target": target,
            "candidates": [
                {
                    "ref": target,
                    "label": "年度报告",
                    "status": "DRAFT",
                }
            ],
            "truncated": False,
        }

    async def fake_resolve_delivery(_db, *, user, workspace_id, payload):
        return {
            "status": "resolved",
            "delivery": delivery,
            "writable": True,
        }

    monkeypatch.setattr(bot_collaboration_client, "fetch_catalog", fake_fetch_catalog)
    monkeypatch.setattr(bot_collaboration_client, "resolve_scope", fake_resolve_scope)
    monkeypatch.setattr(bot_collaboration_client, "resolve_target", fake_resolve_target)
    monkeypatch.setattr(bot_collaboration_client, "resolve_delivery", fake_resolve_delivery)


async def test_task_brief_form_reads_plane_directory_and_previews_without_writing(integration, monkeypatch):
    """表单保留不可用原因和参数，解析成功但不创建事项、线程或自动化。"""
    member = await _user(integration, "manifest-member")
    instance_id = await _add_instance(
        integration,
        owner=member,
        params_schema={
            "type": "object",
            "properties": {
                "lookback_days": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 30,
                    "default": 7,
                    "title": "回看天数",
                }
            },
        },
    )
    _install_fake_plane(monkeypatch)

    response = await integration.client.get(
        "/api/bots/workbench-projection",
        headers=integration.member,
        params={"instance_id": instance_id},
    )
    assert response.status_code == 200
    form = await integration.client.get(
        f"/api/bots/{instance_id}/task-brief-form",
        headers=integration.member,
        params={"surface": "dispatch"},
    )
    assert form.status_code == 200, form.text
    payload = form.json()
    assert payload["surface"] == "dispatch"
    assert payload["available"] is True
    assert payload["time_window"]["fields"][0]["key"] == "lookback_days"
    by_id = {item["capability_id"]: item for item in payload["write_policy"]["items"]}
    assert by_id["plane.report.save_draft"]["input_fields"][0]["key"] == "body_markdown"
    assert by_id["plane.example.retired"]["available"] is False
    assert by_id["plane.example.retired"]["reason_code"] == "capability_unavailable"
    rendered = form.text
    for forbidden in (
        "SECRET-PROMPT",
        "secret-token",
        "/home/private/workspace",
        "raw-schema-secret",
        '"input_schema"',
    ):
        assert forbidden not in rendered

    resolved = await integration.client.post(
        f"/api/bots/{instance_id}/task-brief-form/resolve",
        headers=integration.member,
        params={"surface": "dispatch"},
        json={
            "scope": {"relation_modes": ["responsible"]},
            "target": _target_ref(),
            "delivery": {"kind": "DOMAIN_OBJECT"},
            "declared_capabilities": [{"capability_id": "plane.report.save_draft", "version": "1"}],
            "params": {"lookback_days": 7},
        },
    )
    assert resolved.status_code == 200, resolved.text
    preview = resolved.json()
    assert preview["can_submit"] is True
    assert preview["scope"]["resolved"]["object_count"] == 1
    assert preview["target"]["selected"]["label"] == "年度报告"
    assert preview["delivery"]["resolved"]["delivery"] == _delivery_ref()

    async with integration.db() as db:
        for model in (BotItem, BotThread, BotAutomation):
            count = await db.scalar(select(func.count()).select_from(model).where(model.instance_id == instance_id))
            assert count == 0


async def test_task_brief_form_visibility_and_management_boundaries(integration, monkeypatch):
    """不可见实例返回不存在，非管理者的自动化表单返回禁止。"""
    member = await _user(integration, "manifest-member")
    admin = await _user(integration, "manifest-admin")
    member_instance = await _add_instance(integration, owner=member)
    hidden_instance = await _add_instance(integration, owner=admin)
    _install_fake_plane(monkeypatch)

    hidden = await integration.client.get(
        f"/api/bots/{hidden_instance}/task-brief-form",
        headers=integration.member,
        params={"surface": "dispatch"},
    )
    assert hidden.status_code == 404
    assert hidden.json()["code"] == "bot_instance_not_found"

    forbidden = await integration.client.post(
        f"/api/bots/{member_instance}/task-brief-form/resolve",
        headers=integration.admin,
        params={"surface": "automation"},
        json={},
    )
    assert forbidden.status_code == 403
    assert forbidden.json()["code"] == "bot_forbidden"


async def test_task_brief_form_keeps_saved_automation_and_rejects_stale_target(integration, monkeypatch):
    """已有自动化可继续编辑，但目标版本变化时不静默替换。"""
    member = await _user(integration, "manifest-member")
    instance_id = await _add_instance(
        integration,
        owner=member,
        params_schema={
            "type": "object",
            "properties": {
                "lookback_days": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 30,
                    "default": 7,
                    "title": "回看天数",
                }
            },
        },
    )
    automation_id = await _add_automation(
        integration,
        instance_id=instance_id,
        task_brief={
            "intent": "生成周度摘要",
            "scope": {"provider": "plane", "relation_modes": ["responsible"]},
            "target": _target_ref("report-v1"),
            "delivery": _delivery_ref("report-v1"),
        },
        declared_capabilities=[{"capability_id": "plane.report.save_draft", "version": "1"}],
        params={"lookback_days": 7},
    )
    _install_fake_plane(monkeypatch, target_version="report-v2")

    form = await integration.client.get(
        f"/api/bots/{instance_id}/task-brief-form",
        headers=integration.member,
        params={"surface": "automation", "automation_id": automation_id},
    )
    assert form.status_code == 200, form.text
    payload = form.json()
    assert payload["selection"]["declared_capabilities"] == [
        {"capability_id": "plane.report.save_draft", "version": "1"}
    ]
    assert payload["selection"]["params"]["lookback_days"] == 7
    assert payload["intent"] == "生成周度摘要"
    assert payload["can_submit"] is False
    assert any(
        item["section"] == "target" and item["reason_code"] == "bot_collaboration_target_changed"
        for item in payload["errors"]
    )

    async with integration.db() as db:
        row = await db.scalar(select(BotAutomation).where(BotAutomation.id == automation_id))
        assert row.task_brief["target"]["version"] == "report-v1"
        assert row.revision == 1

    wrong_owner = await integration.client.get(
        f"/api/bots/{instance_id}/task-brief-form",
        headers=integration.member,
        params={"surface": "automation", "automation_id": str(uuid.uuid4())},
    )
    assert wrong_owner.status_code == 422
    assert wrong_owner.json()["code"] == "bot_automation_invalid"


async def test_task_brief_form_without_plane_binding_keeps_param_form_and_reason(integration):
    """未接入 Plane 时仍可查看清单参数，其他节带稳定原因而不是丢失。"""
    member = await _user(integration, "manifest-member")
    instance_id = await _add_instance(
        integration,
        owner=member,
        plane_workspace_id=None,
        params_schema={
            "type": "object",
            "properties": {
                "lookback_days": {
                    "type": "integer",
                    "minimum": 1,
                    "default": 7,
                    "title": "回看天数",
                }
            },
        },
    )
    response = await integration.client.get(
        f"/api/bots/{instance_id}/task-brief-form",
        headers=integration.member,
        params={"surface": "dispatch"},
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["available"] is False
    assert payload["reason_code"] == "plane_workspace_not_bound"
    assert payload["time_window"]["available"] is True
    assert payload["write_policy"] == {
        "available": False,
        "reason_code": "plane_workspace_not_bound",
        "reason": "实例尚未接入 Plane 工作区。",
        "items": [],
    }


async def test_task_brief_form_seeds_effective_inherited_automation_params(integration):
    """派发表单回显既有继承参数，用户只改一个字段时不会把其他值覆盖成 schema 默认。"""
    member = await _user(integration, "manifest-member")
    instance_id = await _add_instance(
        integration,
        owner=member,
        plane_workspace_id=None,
        params_schema={
            "type": "object",
            "properties": {
                "lookback_days": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 30,
                    "default": 7,
                    "title": "回看天数",
                },
                "grace_days": {
                    "type": "integer",
                    "minimum": 0,
                    "maximum": 30,
                    "default": 2,
                    "title": "宽限天数",
                },
            },
        },
    )
    await _add_automation(
        integration,
        instance_id=instance_id,
        params={"lookback_days": 14},
    )

    response = await integration.client.get(
        f"/api/bots/{instance_id}/task-brief-form",
        headers=integration.member,
        params={"surface": "dispatch"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["selection"]["params"] == {
        "lookback_days": 14,
        "grace_days": 2,
    }


async def test_new_automation_form_defaults_to_runtime_thread_artifact(integration, monkeypatch):
    """新建自动化默认使用当前对话产物，保存时由运行层绑定真实 Thread。"""
    member = await _user(integration, "manifest-member")
    instance_id = await _add_instance(integration, owner=member)
    _install_fake_plane(monkeypatch)

    response = await integration.client.get(
        f"/api/bots/{instance_id}/task-brief-form",
        headers=integration.member,
        params={"surface": "automation"},
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["selection"]["delivery"] == {"kind": "THREAD_ARTIFACT"}
    assert payload["delivery"]["resolved"]["delivery"] == {
        "provider": "synlora",
        "kind": "THREAD_ARTIFACT",
        "object_id": "current",
        "version": "1",
    }
    assert payload["delivery"]["resolved"]["binding_label"] == "运行创建后绑定当前持续对话"
    assert payload["can_submit"] is True


async def test_new_automation_thread_default_works_without_plane_binding(integration):
    """非 Plane 实例的原生对话产物自动化不需要目录或工作区。"""
    member = await _user(integration, "manifest-member")
    instance_id = await _add_instance(integration, owner=member, plane_workspace_id=None)
    response = await integration.client.get(
        f"/api/bots/{instance_id}/task-brief-form",
        headers=integration.member,
        params={"surface": "automation"},
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["available"] is False
    assert payload["selection"]["delivery"] == {"kind": "THREAD_ARTIFACT"}
    assert payload["delivery"]["resolved"]["delivery"]["kind"] == "THREAD_ARTIFACT"
    assert payload["can_submit"] is True
