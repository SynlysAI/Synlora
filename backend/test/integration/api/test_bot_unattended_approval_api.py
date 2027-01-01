"""无人值守写入批准治理入口的真实 HTTP 边界：启用者只读，平台管理员创建与撤销。"""

# ruff: noqa: F811

from __future__ import annotations

import json
import threading
import uuid
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from test_plane_agent_manifest_api import WORKSPACE, integration  # noqa: F401
from yuxi.services import bot_collaboration_client, plane_bot_client
from yuxi.services.plane_auth_service import PlaneConfig
from yuxi.storage.postgres.models_business import BotInstance, Department, PlaneAccountLink, User
from yuxi.utils.auth_utils import AuthUtils

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]

OWNER_PLANE_USER = "aaaaaaaa-0000-4000-8000-000000000001"
ADMIN_PLANE_USER = "aaaaaaaa-0000-4000-8000-000000000002"
MEMBER_PLANE_USER = "aaaaaaaa-0000-4000-8000-000000000003"
SAVE_DRAFT = "plane.report.save_draft"
SUBMIT = "plane.report.submit"
CONSTRAINTS = {
    "scope_relation_modes": ["responsible"],
    "target_kinds": ["periodic_report"],
    "target_object_ids": ["22222222-2222-4222-8222-222222222222"],
    "delivery_kinds": ["DOMAIN_OBJECT"],
}
_BODY_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["body_markdown"],
    "properties": {"body_markdown": {"type": "string", "minLength": 1, "maxLength": 500}},
}


def _catalog_payload() -> dict:
    def capability(capability_id: str, action_key: str, *, rules: list[str], unattended_policy: str) -> dict:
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

    return {
        "schema_version": "plane-bot-capability-catalog.v1",
        "catalog_revision": "catalog-api",
        "workspace_id": WORKSPACE,
        "can_approve_unattended": True,
        "workspace_member": True,
        "capabilities": [
            capability(SAVE_DRAFT, "report.save_draft", rules=[], unattended_policy="approval_required"),
            capability(
                SUBMIT,
                "report.submit",
                rules=["plane.report.submit.confirmation.v1"],
                unattended_policy="forbidden",
            ),
        ],
    }


@pytest.fixture(scope="session", autouse=True)
def ensure_live_api_schema():
    """本文件使用 Agent 清单 API 的隔离 Schema。"""


@pytest.fixture(scope="session", autouse=True)
def cleanup_test_knowledge_resources():
    """本文件不创建知识库资源。"""


@pytest.fixture(scope="session", autouse=True)
def cleanup_test_sandboxes():
    """本文件不创建运行沙盒。"""


class _StubState:
    def __init__(self):
        self.approvals: dict[str, dict] = {}
        self.admin_plane_users = {ADMIN_PLANE_USER}
        self.revoke_calls: list[str] = []

    def payload(self, approval: dict, *, admin: bool) -> dict:
        body = {
            "schema_version": "plane-bot-unattended-approval.v1",
            "approval_id": approval["approval_id"],
            "instance_id": approval["instance_id"],
            "capability_id": approval["capability_id"],
            "capability_version": approval["capability_version"],
            "status": approval["status"],
            "effective_status": approval["effective_status"],
            "revoked_at": approval["revoked_at"],
            "revoke_reason": approval["revoke_reason"],
        }
        if admin:
            body.update(
                {
                    "policy_revision": "policy-api",
                    "catalog_revision": "catalog-api",
                    "constraints": approval["constraints"],
                    "approved_by": ADMIN_PLANE_USER,
                    "approved_at": approval["approved_at"],
                    "revoked_by": approval["revoked_by"],
                }
            )
        return body


class _ApprovalHandler(BaseHTTPRequestHandler):
    state: _StubState

    def log_message(self, *_args):
        return None

    def _json(self, body: dict, status: int = 200) -> None:
        raw = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _read(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if not length:
            return {}
        try:
            value = json.loads(self.rfile.read(length))
        except ValueError:
            return {}
        return value if isinstance(value, dict) else {}

    def _is_admin(self) -> bool:
        return str(self.headers.get("X-Plane-User-ID") or "") in self.state.admin_plane_users

    def _deny_admin(self) -> None:
        self._json(
            {"code": "bot_collaboration_admin_required", "message": "只有平台管理员可以批准", "details": {}}, 403
        )

    def do_GET(self):  # noqa: N802
        path, _, query = self.path.partition("?")
        if path.endswith("/catalog/"):
            self._json(_catalog_payload())
            return
        if not path.endswith("/unattended-approvals/"):
            self._json({"code": "not_found"}, 404)
            return
        instance_id = ""
        for part in query.split("&"):
            if part.startswith("instance_id="):
                instance_id = part.split("=", 1)[1]
        admin = self._is_admin()
        if not admin and not instance_id:
            self._deny_admin()
            return
        approvals = [
            self.state.payload(approval, admin=admin)
            for approval in self.state.approvals.values()
            if not instance_id or approval["instance_id"] == instance_id
        ]
        self._json(
            {
                "schema_version": "plane-bot-unattended-approval.v1",
                "can_manage": admin,
                "approvals": approvals,
            }
        )

    def do_POST(self):  # noqa: N802
        path = self.path.split("?", 1)[0]
        body = self._read()
        if not self._is_admin():
            self._deny_admin()
            return
        if path.endswith("/unattended-approvals/"):
            if str(body.get("capability_id") or "") != SAVE_DRAFT:
                self._json(
                    {"code": "bot_collaboration_unattended_forbidden", "message": "禁止无人值守", "details": {}}, 422
                )
                return
            approval_id = str(uuid.uuid4())
            approval = {
                "approval_id": approval_id,
                "instance_id": str(body.get("instance_id") or ""),
                "capability_id": SAVE_DRAFT,
                "capability_version": str(body.get("capability_version") or ""),
                "constraints": dict(body.get("constraints") or {}),
                "status": "ACTIVE",
                "effective_status": "ACTIVE",
                "approved_at": datetime.now(UTC).isoformat(),
                "revoked_by": None,
                "revoked_at": None,
                "revoke_reason": "",
            }
            self.state.approvals[approval_id] = approval
            self._json(self.state.payload(approval, admin=True), 201)
            return
        if path.endswith("/revoke/"):
            parts = [part for part in path.split("/") if part]
            approval_id = parts[parts.index("unattended-approvals") + 1]
            self.state.revoke_calls.append(approval_id)
            approval = self.state.approvals.get(approval_id)
            if approval is None:
                self._json({"code": "bot_collaboration_approval_not_found"}, 404)
                return
            approval.update(
                {
                    "status": "REVOKED",
                    "effective_status": "REVOKED",
                    "revoked_by": ADMIN_PLANE_USER,
                    "revoked_at": datetime.now(UTC).isoformat(),
                    "revoke_reason": str(body.get("reason") or "管理员撤销")[:500],
                }
            )
            self._json(self.state.payload(approval, admin=True))
            return
        self._json({"code": "not_found"}, 404)


def _instance_row(*, instance_id: str, owner_uid: str, plane_workspace_id: str | None) -> BotInstance:
    return BotInstance(
        id=instance_id,
        bot_slug="plane-topic-patrol",
        manifest_revision="rev",
        manifest_snapshot={},
        visibility="personal",
        scope_key=f"user:{owner_uid}:{instance_id}",
        owner_uid=owner_uid,
        plane_workspace_id=plane_workspace_id,
        plane_workspace_key=plane_workspace_id or "",
        plane_workspace_slug="lab" if plane_workspace_id else "",
        plane_ask_scope="",
        approval_mode="always_trust",
        status="ACTIVE",
        creation_request_id=f"create-{uuid.uuid4().hex}",
        creation_intent_hash="intent",
    )


@pytest.fixture
async def approvals(integration, monkeypatch):
    """补齐 Plane 身份映射，并用本地 HTTP stub 复现 Plane 批准接口。"""
    state = _StubState()
    handler = type("ApprovalApiHandler", (_ApprovalHandler,), {"state": state})
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    async def fake_fetch_bot_scopes(db, *, user, workspace_id, org_unit_ids=None):
        return {
            "schema_version": plane_bot_client.BOT_SCOPES_SCHEMA_VERSION,
            "workspace_id": str(workspace_id),
            "authority": {"is_main_pi": False, "is_research_admin": False, "is_workspace_admin": False},
            "is_research_member": True,
        }

    monkeypatch.setattr(plane_bot_client, "fetch_bot_scopes", fake_fetch_bot_scopes)
    monkeypatch.setattr(
        bot_collaboration_client,
        "plane_config",
        PlaneConfig(
            plane_base_url=f"http://127.0.0.1:{server.server_address[1]}",
            plane_service_token="service-token-approval-api",
        ),
    )

    instance_id = str(uuid.uuid4())
    unbound_id = str(uuid.uuid4())
    async with integration.db() as db:
        member = await db.scalar(select(User).where(User.uid == "manifest-member"))
        superadmin = await db.scalar(select(User).where(User.uid == "manifest-superadmin"))
        department = await db.scalar(select(Department))
        foreign_superadmin = User(
            username="approval-superadmin",
            uid="approval-superadmin",
            password_hash="unused",
            role="superadmin",
        )
        foreign_superadmin.department = department
        db.add(foreign_superadmin)
        await db.flush()
        for user, plane_user_id in (
            (member, OWNER_PLANE_USER),
            (superadmin, ADMIN_PLANE_USER),
            (foreign_superadmin, MEMBER_PLANE_USER),
        ):
            db.add(
                PlaneAccountLink(
                    account_link_id=f"approval-link-{user.uid}",
                    plane_workspace_id=WORKSPACE,
                    plane_user_id=plane_user_id,
                    synlora_user_id=int(user.id),
                    synlora_username=str(user.username),
                )
            )
        db.add(_instance_row(instance_id=instance_id, owner_uid=str(member.uid), plane_workspace_id=WORKSPACE))
        db.add(_instance_row(instance_id=unbound_id, owner_uid=str(member.uid), plane_workspace_id=None))
        await db.commit()
        foreign_token = AuthUtils.create_access_token({"sub": str(foreign_superadmin.id)})
    try:
        yield SimpleNamespace(
            client=integration.client,
            member=integration.member,
            superadmin=integration.superadmin,
            foreign_superadmin={"Authorization": f"Bearer {foreign_token}"},
            instance_id=instance_id,
            unbound_id=unbound_id,
            state=state,
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _create_payload(**changes) -> dict:
    payload = {
        "request_id": f"approval-{uuid.uuid4().hex[:16]}",
        "capability_id": SAVE_DRAFT,
        "capability_version": "1",
        "constraints": CONSTRAINTS,
    }
    payload.update(changes)
    return payload


async def test_owner_reads_status_only_and_cannot_manage(approvals):
    """启用者只能读取本人实例的批准状态，创建与撤销在 Synlora 边界就被拒绝。"""
    listed = await approvals.client.get(
        f"/api/bots/{approvals.instance_id}/unattended-approvals", headers=approvals.member
    )
    assert listed.status_code == 200, listed.text
    assert listed.json() == {
        "schema_version": "plane-bot-unattended-approval.v1",
        "can_manage": False,
        "approvals": [],
    }

    created = await approvals.client.post(
        f"/api/bots/{approvals.instance_id}/unattended-approvals",
        headers=approvals.member,
        json=_create_payload(),
    )
    assert created.status_code == 403, created.text
    assert created.json()["code"] == "bot_forbidden"

    revoked = await approvals.client.post(
        f"/api/bots/{approvals.instance_id}/unattended-approvals/{uuid.uuid4()}/revoke",
        headers=approvals.member,
        json={"reason": "尝试越权撤销"},
    )
    assert revoked.status_code == 403, revoked.text
    assert revoked.json()["code"] == "bot_forbidden"
    assert approvals.state.approvals == {}
    assert approvals.state.revoke_calls == []


async def test_platform_admin_creates_lists_and_revokes(approvals):
    """平台管理员创建、读取完整记录并撤销；启用者随后只看到状态。"""
    created = await approvals.client.post(
        f"/api/bots/{approvals.instance_id}/unattended-approvals",
        headers=approvals.superadmin,
        json=_create_payload(),
    )
    assert created.status_code == 201, created.text
    approval = created.json()
    assert approval["status"] == "ACTIVE"
    assert approval["constraints"] == CONSTRAINTS
    assert approval["instance_id"] == approvals.instance_id

    admin_view = await approvals.client.get(
        f"/api/bots/{approvals.instance_id}/unattended-approvals", headers=approvals.superadmin
    )
    assert admin_view.status_code == 200, admin_view.text
    assert admin_view.json()["can_manage"] is True
    assert admin_view.json()["approvals"][0]["constraints"] == CONSTRAINTS

    owner_view = await approvals.client.get(
        f"/api/bots/{approvals.instance_id}/unattended-approvals", headers=approvals.member
    )
    assert owner_view.status_code == 200, owner_view.text
    owner_approval = owner_view.json()["approvals"][0]
    assert owner_approval["approval_id"] == approval["approval_id"]
    assert "constraints" not in owner_approval
    assert "approved_by" not in owner_approval

    revoked = await approvals.client.post(
        f"/api/bots/{approvals.instance_id}/unattended-approvals/{approval['approval_id']}/revoke",
        headers=approvals.superadmin,
        json={"reason": "范围调整"},
    )
    assert revoked.status_code == 200, revoked.text
    assert revoked.json()["status"] == "REVOKED"
    assert revoked.json()["revoke_reason"] == "范围调整"
    assert approvals.state.revoke_calls == [approval["approval_id"]]


async def test_plane_admin_authority_is_enforced_for_synlora_superadmin(approvals):
    """Synlora 超级管理员仍需 Plane 平台管理员身份；Plane 拒绝时返回稳定错误码。"""
    created = await approvals.client.post(
        f"/api/bots/{approvals.instance_id}/unattended-approvals",
        headers=approvals.foreign_superadmin,
        json=_create_payload(),
    )
    assert created.status_code == 403, created.text
    assert created.json()["code"] == "bot_collaboration_admin_required"
    assert approvals.state.approvals == {}


async def test_invalid_requests_and_unbound_instance_are_rejected(approvals):
    """未知字段、非法约束、禁止无人值守的能力、不存在或非法的批准标识与未接入工作区的实例都显式失败。"""
    unknown = await approvals.client.post(
        f"/api/bots/{approvals.instance_id}/unattended-approvals",
        headers=approvals.superadmin,
        json=_create_payload(mcp_token="secret"),
    )
    assert unknown.status_code == 422, unknown.text
    assert unknown.json()["code"] == "bot_collaboration_invalid_request"

    bad_constraints = await approvals.client.post(
        f"/api/bots/{approvals.instance_id}/unattended-approvals",
        headers=approvals.superadmin,
        json=_create_payload(constraints={"target_kinds": "periodic_report"}),
    )
    assert bad_constraints.status_code == 422, bad_constraints.text
    assert bad_constraints.json()["code"] == "bot_collaboration_invalid_request"

    forbidden_capability = await approvals.client.post(
        f"/api/bots/{approvals.instance_id}/unattended-approvals",
        headers=approvals.superadmin,
        json=_create_payload(capability_id="plane.report.submit"),
    )
    assert forbidden_capability.status_code == 422, forbidden_capability.text
    assert forbidden_capability.json()["code"] == "bot_collaboration_unattended_forbidden"

    missing = await approvals.client.post(
        f"/api/bots/{approvals.instance_id}/unattended-approvals/{uuid.uuid4()}/revoke",
        headers=approvals.superadmin,
        json={"reason": "不存在"},
    )
    assert missing.status_code == 404, missing.text
    assert missing.json()["code"] == "bot_collaboration_approval_not_found"
    assert approvals.state.revoke_calls == []

    unknown_revoke = await approvals.client.post(
        f"/api/bots/{approvals.instance_id}/unattended-approvals/{uuid.uuid4()}/revoke",
        headers=approvals.superadmin,
        json={"reason": "不存在", "mcp_token": "secret"},
    )
    assert unknown_revoke.status_code == 422, unknown_revoke.text
    assert unknown_revoke.json()["code"] == "bot_collaboration_invalid_request"
    assert approvals.state.revoke_calls == []

    unbound = await approvals.client.get(
        f"/api/bots/{approvals.unbound_id}/unattended-approvals", headers=approvals.member
    )
    assert unbound.status_code == 409, unbound.text
    assert unbound.json()["code"] == "bot_plane_binding_required"


async def test_capability_catalog_lists_approvable_commands(approvals):
    """治理入口按目录列出可批准的精确命令与无人值守策略。"""
    listed = await approvals.client.get(
        f"/api/bots/{approvals.instance_id}/capability-catalog", headers=approvals.superadmin
    )
    assert listed.status_code == 200, listed.text
    body = listed.json()
    assert body["catalog_revision"] == "catalog-api"
    assert body["can_approve_unattended"] is True
    assert [(item["capability_id"], item["unattended_policy"]) for item in body["capabilities"]] == [
        (SAVE_DRAFT, "approval_required"),
        (SUBMIT, "forbidden"),
    ]
    assert body["capabilities"][0]["target_kinds"] == ["periodic_report"]
