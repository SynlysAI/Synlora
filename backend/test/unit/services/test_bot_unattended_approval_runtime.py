"""M4-C 无人值守写入批准的客户端校验与契约执行方式测试。"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from yuxi.services import bot_collaboration_client, bot_run_contract_service
from yuxi.services.bot_capability_runtime import (
    EXECUTION_MODE_AUTO,
    EXECUTION_MODE_PROPOSAL_ONLY,
)
from yuxi.services.bot_errors import BotError

APPROVAL_ID = "33333333-3333-4333-8333-333333333333"
INSTANCE_ID = "44444444-4444-4444-8444-444444444444"
APPROVER_ID = "55555555-5555-4555-8555-555555555555"
SAVE_DRAFT = "plane.report.save_draft"
SUBMIT = "plane.report.submit"
_BODY_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["body_markdown"],
    "properties": {"body_markdown": {"type": "string", "minLength": 1, "maxLength": 500}},
}
_TARGET = {
    "provider": "plane",
    "kind": "periodic_report",
    "object_id": "22222222-2222-4222-8222-222222222222",
    "version": "report-v1",
}
_DELIVERY = {**_TARGET, "kind": "DOMAIN_OBJECT"}


def _descriptor(capability_id: str, action_key: str, *, rules: list[str], unattended_policy: str) -> dict:
    return {
        "capability_id": capability_id,
        "version": "1",
        "provider": "plane",
        "protocol_version": 1,
        "title": action_key,
        "description": "",
        "action_key": action_key,
        "input_schema": _BODY_SCHEMA,
        "target_kinds": ["periodic_report"],
        "delivery_kinds": ["DOMAIN_OBJECT"],
        "required_confirmation_rules": rules,
        "risk": "high" if rules else "medium",
        "reversible": not rules,
        "unattended_policy": unattended_policy,
        "lifecycle": "active",
        "policy_id": "plane.weekly-report.v1",
    }


def _catalog() -> dict:
    return {
        "schema_version": "plane-bot-capability-catalog.v1",
        "catalog_revision": "catalog-rev-1",
        "capabilities": [
            _descriptor(SAVE_DRAFT, "report.save_draft", rules=[], unattended_policy="approval_required"),
            _descriptor(
                SUBMIT,
                "report.submit",
                rules=["plane.report.submit.confirmation.v1"],
                unattended_policy="forbidden",
            ),
        ],
    }


def _approval_payload(**changes) -> dict:
    payload = {
        "schema_version": "plane-bot-unattended-approval.v1",
        "approval_id": APPROVAL_ID,
        "instance_id": INSTANCE_ID,
        "capability_id": SAVE_DRAFT,
        "capability_version": "1",
        "policy_revision": "policy-1",
        "catalog_revision": "catalog-rev-1",
        "constraints": {"target_kinds": ["periodic_report"]},
        "status": "ACTIVE",
        "effective_status": "ACTIVE",
        "approved_by": APPROVER_ID,
        "approved_at": "2027-01-01T00:00:00Z",
        "revoked_by": None,
        "revoked_at": None,
        "revoke_reason": "",
    }
    payload.update(changes)
    return payload


def _status_payload() -> dict:
    return {
        key: value
        for key, value in _approval_payload().items()
        if key
        in {
            "schema_version",
            "approval_id",
            "instance_id",
            "capability_id",
            "capability_version",
            "status",
            "effective_status",
            "revoked_at",
            "revoke_reason",
        }
    }


async def _call_list(monkeypatch, body: dict, *, instance_id: str = INSTANCE_ID) -> dict:
    async def fake_request(*_args, **_kwargs):
        return body

    monkeypatch.setattr(bot_collaboration_client, "_request", fake_request)
    return await bot_collaboration_client.list_unattended_approvals(
        object(),
        user=SimpleNamespace(uid="user-1"),
        workspace_id="workspace-1",
        instance_id=instance_id,
    )


@pytest.mark.asyncio
async def test_approval_list_accepts_admin_and_owner_views(monkeypatch):
    admin = await _call_list(
        monkeypatch,
        {
            "schema_version": "plane-bot-unattended-approval.v1",
            "can_manage": True,
            "approvals": [_approval_payload()],
        },
    )
    assert admin["can_manage"] is True
    assert admin["approvals"][0]["constraints"] == {"target_kinds": ["periodic_report"]}

    owner = await _call_list(
        monkeypatch,
        {
            "schema_version": "plane-bot-unattended-approval.v1",
            "can_manage": False,
            "approvals": [_status_payload()],
        },
    )
    assert owner["can_manage"] is False
    assert "constraints" not in owner["approvals"][0]


@pytest.mark.asyncio
async def test_approval_list_accepts_null_revocation_fields(monkeypatch):
    """未撤销的批准允许撤销原因为空；撤销原因类型错误仍然失败关闭。"""
    listed = await _call_list(
        monkeypatch,
        {
            "schema_version": "plane-bot-unattended-approval.v1",
            "can_manage": True,
            "approvals": [_approval_payload(revoke_reason=None)],
        },
    )
    assert listed["approvals"][0]["revoke_reason"] is None

    with pytest.raises(BotError) as rejected:
        await _call_list(
            monkeypatch,
            {
                "schema_version": "plane-bot-unattended-approval.v1",
                "can_manage": True,
                "approvals": [_approval_payload(revoke_reason=7)],
            },
        )
    assert rejected.value.code == "bot_collaboration_unavailable"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("body", "code"),
    [
        (
            {
                "schema_version": "plane-bot-unattended-approval.v1",
                "can_manage": True,
                "approvals": [_approval_payload(mcp_token="secret")],
            },
            "bot_collaboration_unavailable",
        ),
        (
            {
                "schema_version": "plane-bot-unattended-approval.v2",
                "can_manage": True,
                "approvals": [],
            },
            "bot_collaboration_protocol_unsupported",
        ),
        (
            {
                "schema_version": "plane-bot-unattended-approval.v1",
                "can_manage": True,
                "approvals": [_approval_payload(approval_id="not-a-uuid")],
            },
            "bot_collaboration_unavailable",
        ),
        (
            {
                "schema_version": "plane-bot-unattended-approval.v1",
                "can_manage": True,
                "approvals": [_approval_payload(status="PENDING")],
            },
            "bot_collaboration_unavailable",
        ),
        (
            {
                "schema_version": "plane-bot-unattended-approval.v1",
                "can_manage": True,
                "approvals": [_approval_payload(approved_at="2027-01-01T00:00:00")],
            },
            "bot_collaboration_unavailable",
        ),
        (
            {
                "schema_version": "plane-bot-unattended-approval.v1",
                "can_manage": True,
                "approvals": [_approval_payload()],
                "page": 2,
            },
            "bot_collaboration_unavailable",
        ),
    ],
)
async def test_approval_list_fails_closed_on_invalid_records(monkeypatch, body, code):
    with pytest.raises(BotError) as rejected:
        await _call_list(monkeypatch, body)
    assert rejected.value.code == code


@pytest.mark.asyncio
async def test_approval_list_rejects_other_instance(monkeypatch):
    with pytest.raises(BotError) as rejected:
        await _call_list(
            monkeypatch,
            {
                "schema_version": "plane-bot-unattended-approval.v1",
                "can_manage": True,
                "approvals": [_approval_payload()],
            },
            instance_id="66666666-6666-4666-8666-666666666666",
        )
    assert rejected.value.code == "bot_collaboration_unavailable"


@pytest.mark.asyncio
async def test_approval_create_and_revoke_use_uuid_path_and_reason(monkeypatch):
    calls: list[dict] = []

    async def fake_request(_db, **kwargs):
        calls.append(kwargs)
        return _approval_payload()

    monkeypatch.setattr(bot_collaboration_client, "_request", fake_request)
    user = SimpleNamespace(uid="user-1")
    created = await bot_collaboration_client.create_unattended_approval(
        object(),
        user=user,
        workspace_id="workspace-1",
        payload={"instance_id": INSTANCE_ID, "request_id": "approval-1"},
    )
    assert created["approval_id"] == APPROVAL_ID
    assert calls[0]["path"] == "unattended-approvals/"
    assert calls[0]["payload"] == {"instance_id": INSTANCE_ID, "request_id": "approval-1"}

    await bot_collaboration_client.revoke_unattended_approval(
        object(),
        user=user,
        workspace_id="workspace-1",
        approval_id=APPROVAL_ID,
        reason="范围调整",
    )
    assert calls[1]["path"] == f"unattended-approvals/{APPROVAL_ID}/revoke/"
    assert calls[1]["payload"] == {"reason": "范围调整"}

    with pytest.raises(BotError) as rejected:
        await bot_collaboration_client.revoke_unattended_approval(
            object(),
            user=user,
            workspace_id="workspace-1",
            approval_id="../../proposals",
            reason="",
        )
    assert rejected.value.code == "bot_collaboration_unavailable"
    assert len(calls) == 2


def _install_contract_fakes(monkeypatch, *, unattended_response) -> list[dict]:
    """安装契约准备所需的 Plane 替身，并返回授权调用记录。"""
    calls: list[dict] = []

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

    async def fake_target(*_args, **_kwargs):
        return {"status": "resolved", "target": _TARGET, "policy_revision": "target-policy"}

    async def fake_delivery(*_args, **_kwargs):
        return {"status": "resolved", "delivery": _DELIVERY, "policy_revision": "delivery-policy"}

    async def fake_authorize(_db, *, user, workspace_id, payload):
        calls.append(payload)
        declared = payload["declared_capabilities"]
        if not payload["unattended"]:
            return {
                "catalog_revision": "catalog-rev-1",
                "policy_revision": "policy-1",
                "authorization_ref": "auth-attended",
                "effective_capabilities": [
                    {"capability_id": item["capability_id"], "version": item["version"]} for item in declared
                ],
                "denied": [],
                "expires_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
            }
        return unattended_response(declared)

    monkeypatch.setattr("yuxi.services.bot_collaboration_client.fetch_catalog", fake_catalog)
    monkeypatch.setattr("yuxi.services.bot_collaboration_client.resolve_scope", fake_scope)
    monkeypatch.setattr("yuxi.services.bot_collaboration_client.resolve_target", fake_target)
    monkeypatch.setattr("yuxi.services.bot_collaboration_client.resolve_delivery", fake_delivery)
    monkeypatch.setattr("yuxi.services.bot_collaboration_client.authorize_capabilities", fake_authorize)
    return calls


async def _prepare(monkeypatch, *, unattended_response, unattended: bool = True):
    calls = _install_contract_fakes(monkeypatch, unattended_response=unattended_response)
    prepared = await bot_run_contract_service.prepare_collaboration_contract(
        object(),
        instance=SimpleNamespace(id=INSTANCE_ID, plane_workspace_id="workspace-1"),
        user=SimpleNamespace(uid="user-1"),
        run_id="run-1",
        intent="保存周报草稿",
        collaboration={
            "target": _TARGET,
            "delivery": _DELIVERY,
            "declared_capabilities": [
                {"capability_id": SAVE_DRAFT, "version": "1"},
                {"capability_id": SUBMIT, "version": "1"},
            ],
            "unattended": unattended,
        },
    )
    return prepared, calls


def _unattended_authorization(declared, *, approval_id: str | None, policy_revision: str = "policy-1"):
    effective = []
    denied = []
    for item in declared:
        if item["capability_id"] == SUBMIT:
            denied.append({**item, "reason": "mandatory_confirmation"})
            continue
        effective.append({**item, "approval_id": approval_id})
    return {
        "catalog_revision": "catalog-rev-1",
        "policy_revision": policy_revision,
        "authorization_ref": "auth-unattended",
        "effective_capabilities": effective,
        "denied": denied,
        "expires_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
    }


@pytest.mark.asyncio
async def test_unattended_contract_marks_only_approved_capability_auto(monkeypatch):
    prepared, calls = await _prepare(
        monkeypatch,
        unattended_response=lambda declared: _unattended_authorization(declared, approval_id=APPROVAL_ID),
    )
    assert [payload["unattended"] for payload in calls] == [False, True]
    assert prepared.unattended is True
    assert prepared.auto_capabilities == frozenset({(SAVE_DRAFT, "1")})
    assert prepared.approval_references == {(SAVE_DRAFT, "1"): APPROVAL_ID}
    modes = {
        spec["capability_id"]: spec["execution_mode"]
        for spec in bot_run_contract_service.contract_capability_descriptors(prepared)
    }
    assert modes == {SAVE_DRAFT: EXECUTION_MODE_AUTO, SUBMIT: EXECUTION_MODE_PROPOSAL_ONLY}
    annotations = {
        spec["capability_id"]: spec["unattended_approval_id"]
        for spec in bot_run_contract_service.contract_capability_descriptors(prepared)
    }
    assert annotations == {SAVE_DRAFT: APPROVAL_ID, SUBMIT: None}


@pytest.mark.asyncio
@pytest.mark.parametrize("approval_id", [None, ""])
async def test_unattended_contract_without_approval_reference_stays_proposal_only(monkeypatch, approval_id):
    prepared, _calls = await _prepare(
        monkeypatch,
        unattended_response=lambda declared: _unattended_authorization(declared, approval_id=approval_id),
    )
    assert prepared.auto_capabilities == frozenset()


@pytest.mark.asyncio
async def test_unattended_contract_without_approval_stays_proposal_only(monkeypatch):
    def denied(declared):
        return {
            "catalog_revision": "catalog-rev-1",
            "policy_revision": "policy-1",
            "authorization_ref": "auth-unattended",
            "effective_capabilities": [],
            "denied": [{**item, "reason": "unattended_not_approved"} for item in declared],
            "expires_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
        }

    prepared, _calls = await _prepare(monkeypatch, unattended_response=denied)
    assert prepared.auto_capabilities == frozenset()
    assert [item.descriptor.capability_id for item in prepared.installed] == [SAVE_DRAFT, SUBMIT]


@pytest.mark.asyncio
async def test_attended_contract_authorizes_once_without_auto_capabilities(monkeypatch):
    prepared, calls = await _prepare(
        monkeypatch,
        unattended_response=lambda declared: _unattended_authorization(declared, approval_id=APPROVAL_ID),
        unattended=False,
    )
    assert [payload["unattended"] for payload in calls] == [False]
    assert prepared.auto_capabilities == frozenset()


@pytest.mark.asyncio
async def test_unattended_contract_rejects_policy_revision_change(monkeypatch):
    with pytest.raises(BotError) as rejected:
        await _prepare(
            monkeypatch,
            unattended_response=lambda declared: _unattended_authorization(
                declared,
                approval_id=APPROVAL_ID,
                policy_revision="policy-2",
            ),
        )
    assert rejected.value.code == "bot_collaboration_target_changed"


@pytest.mark.asyncio
async def test_unattended_contract_rejects_invalid_approval_reference(monkeypatch):
    with pytest.raises(BotError) as rejected:
        await _prepare(
            monkeypatch,
            unattended_response=lambda declared: _unattended_authorization(declared, approval_id="not-a-uuid"),
        )
    assert rejected.value.code == "bot_collaboration_capability_denied"


def _runtime_context(descriptor: dict, *, unattended: bool = True, installed_rules: list[dict] | None = None) -> dict:
    return {
        "expires_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
        "unattended": unattended,
        "capabilities": [{"capability_id": descriptor["capability_id"], "version": descriptor["version"]}],
        "capability_descriptors": [descriptor],
        "installed_rules": list(installed_rules or []),
    }


def _draft_descriptor(**changes) -> dict:
    descriptor = {
        "capability_id": SAVE_DRAFT,
        "version": "1",
        "adapter_version": "synlora.plane.report.v1",
        "required_confirmation_rules": [],
    }
    descriptor.update(changes)
    return descriptor


def _submit_descriptor(**changes) -> dict:
    descriptor = {
        "capability_id": SUBMIT,
        "version": "1",
        "adapter_version": "synlora.plane.report.v1",
        "required_confirmation_rules": ["plane.report.submit.confirmation.v1"],
    }
    descriptor.update(changes)
    return descriptor


def test_contract_runtime_context_checks_execution_mode():
    bot_run_contract_service.validate_contract_runtime_context(
        _runtime_context(_draft_descriptor(execution_mode=EXECUTION_MODE_AUTO, unattended_approval_id=APPROVAL_ID))
    )
    # 旧契约没有执行方式标注：运行时复核不要求批准引用，仍然可用。
    bot_run_contract_service.validate_contract_runtime_context(_runtime_context(_draft_descriptor()))

    with pytest.raises(BotError) as unknown:
        bot_run_contract_service.validate_contract_runtime_context(
            _runtime_context(_draft_descriptor(execution_mode="auto"))
        )
    assert unknown.value.code == "bot_collaboration_capability_unavailable"

    with pytest.raises(BotError) as attended:
        bot_run_contract_service.validate_contract_runtime_context(
            _runtime_context(
                _draft_descriptor(execution_mode=EXECUTION_MODE_AUTO, unattended_approval_id=APPROVAL_ID),
                unattended=False,
            )
        )
    assert attended.value.code == "bot_collaboration_capability_denied"

    with pytest.raises(BotError) as missing_approval:
        bot_run_contract_service.validate_contract_runtime_context(
            _runtime_context(_draft_descriptor(execution_mode=EXECUTION_MODE_AUTO))
        )
    assert missing_approval.value.code == "bot_collaboration_capability_unavailable"

    with pytest.raises(BotError) as unexpected_approval:
        bot_run_contract_service.validate_contract_runtime_context(
            _runtime_context(
                _draft_descriptor(execution_mode=EXECUTION_MODE_PROPOSAL_ONLY, unattended_approval_id=APPROVAL_ID)
            )
        )
    assert unexpected_approval.value.code == "bot_collaboration_capability_unavailable"

    with pytest.raises(BotError) as rules:
        bot_run_contract_service.validate_contract_runtime_context(
            _runtime_context(
                _submit_descriptor(
                    execution_mode=EXECUTION_MODE_AUTO,
                    unattended_approval_id=APPROVAL_ID,
                ),
                installed_rules=[
                    {
                        "rule_id": "plane.report.submit.confirmation.v1",
                        "capability_id": SUBMIT,
                        "capability_version": "1",
                        "adapter_version": "synlora.plane.report.v1",
                    }
                ],
            )
        )
    assert rules.value.code == "bot_collaboration_confirmation_required"
