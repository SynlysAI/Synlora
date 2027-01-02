"""M4-C 无人值守写入批准的真实 PostgreSQL 与 Plane HTTP 语义。

Plane 批准接口、授权与提案执行由本地 HTTP stub 复现；Synlora 侧使用真实服务、
真实事务与持久队列。批准命中按真实接口复现：实例、能力、策略修订、目录修订、范围关系子集、
目标与交付类型及可选对象 ID，策略或目录变化后旧批准记为失效；有人值守授权在 stub 中直接放行
全部声明能力，不复现实例可问资格与领域权限。Synlora 只消费授权结果。
"""

from __future__ import annotations

import json
import os
import threading
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest
import pytest_asyncio
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool
from yuxi.services import (
    bot_collaboration_client,
    bot_collaboration_service,
    bot_continuity_service,
    bot_run_contract_service,
    bot_scheduler,
    bot_service,
    plane_bot_client,
)
from yuxi.services.bot_collaboration_contract import collaboration_digest
from yuxi.services.bot_errors import BotError, BotStartFailed
from yuxi.services.plane_auth_service import PlaneConfig
from yuxi.storage.postgres.models_business import (
    Agent,
    AgentRun,
    Base,
    BotCollaborationProposal,
    BotDecision,
    BotExecutionAttempt,
    BotInstance,
    BotItem,
    BotItemEvent,
    BotOutboxCall,
    BotRunContractRevision,
    PlaneAccountLink,
    User,
)

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


@pytest.fixture(scope="session", autouse=True)
def ensure_live_api_schema():
    """本文件使用隔离 PostgreSQL Schema，不依赖运行中的 API。"""


@pytest.fixture(scope="session", autouse=True)
def cleanup_test_knowledge_resources():
    """隔离 Schema 测试没有 HTTP 资源需要清理。"""
    yield


@pytest.fixture(scope="session", autouse=True)
def cleanup_test_sandboxes():
    """隔离 Schema 测试没有 Sandbox 资源需要清理。"""
    yield


WORKSPACE_ID = "ws-m4c"
OWNER_PLANE_USER = "aaaaaaaa-0000-4000-8000-000000000001"
ADMIN_PLANE_USER = "aaaaaaaa-0000-4000-8000-000000000002"
REPORT_TARGET = {
    "provider": "plane",
    "kind": "periodic_report",
    "object_id": "22222222-2222-4222-8222-222222222222",
    "version": "report-v1",
}
REPORT_DELIVERY = {
    "provider": "plane",
    "kind": "DOMAIN_OBJECT",
    "object_id": "22222222-2222-4222-8222-222222222222",
    "version": "report-v1",
}
OTHER_TARGET = {**REPORT_TARGET, "object_id": "99999999-9999-4999-8999-999999999999"}
SAVE_DRAFT = "plane.report.save_draft"
SUBMIT = "plane.report.submit"
_BODY_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["body_markdown"],
    "properties": {"body_markdown": {"type": "string", "minLength": 1, "maxLength": 500}},
}
_CAPABILITIES = {
    SAVE_DRAFT: {
        "capability_id": SAVE_DRAFT,
        "version": "1",
        "provider": "plane",
        "protocol_version": 1,
        "title": "保存周报草稿",
        "description": "把完整 Markdown 正文保存到本人的可编辑周报。",
        "action_key": "report.save_draft",
        "input_schema": _BODY_SCHEMA,
        "target_kinds": ["periodic_report"],
        "delivery_kinds": ["DOMAIN_OBJECT"],
        "required_confirmation_rules": [],
        "risk": "medium",
        "reversible": True,
        "unattended_policy": "approval_required",
        "lifecycle": "active",
        "policy_id": "plane.weekly-report.v1",
    },
    SUBMIT: {
        "capability_id": SUBMIT,
        "version": "1",
        "provider": "plane",
        "protocol_version": 1,
        "title": "提交周报",
        "description": "提交本人的完整周报。",
        "action_key": "report.submit",
        "input_schema": _BODY_SCHEMA,
        "target_kinds": ["periodic_report"],
        "delivery_kinds": ["DOMAIN_OBJECT"],
        "required_confirmation_rules": ["plane.report.submit.confirmation.v1"],
        "risk": "high",
        "reversible": False,
        "unattended_policy": "forbidden",
        "lifecycle": "active",
        "policy_id": "plane.weekly-report.v1",
    },
}


def _catalog_payload() -> dict:
    return {
        "schema_version": "plane-bot-capability-catalog.v1",
        "catalog_revision": "catalog-m4c",
        "workspace_id": WORKSPACE_ID,
        "can_approve_unattended": False,
        "workspace_member": True,
        "capabilities": list(_CAPABILITIES.values()),
    }


class _PlaneStubState:
    """Plane 批准、授权与提案的可控事实。"""

    def __init__(self):
        self.policy_revision = "policy-m4c"
        self.catalog_revision = "catalog-m4c"
        self.approvals: dict[str, dict] = {}
        self.proposals: dict[str, dict] = {}
        self.proposal_by_request: dict[str, str] = {}
        self.created_requests: list[dict] = []
        self.execute_calls = 0
        self.revoke_calls: list[str] = []
        self.tamper_unattended = False
        self.authorize_calls = 0
        self.lock = threading.Lock()

    def grant(
        self,
        capability_id: str,
        *,
        instance_id: str,
        constraints: dict,
        capability_version: str = "1",
    ) -> dict:
        approval_id = str(uuid.uuid4())
        approval = {
            "approval_id": approval_id,
            "instance_id": str(instance_id),
            "capability_id": capability_id,
            "capability_version": capability_version,
            "policy_revision": self.policy_revision,
            "catalog_revision": self.catalog_revision,
            "constraints": constraints,
            "status": "ACTIVE",
            "approved_by": ADMIN_PLANE_USER,
            "approved_at": datetime.now(UTC).isoformat(),
            "revoked_by": None,
            "revoked_at": None,
            "revoke_reason": "",
        }
        with self.lock:
            self.approvals[approval_id] = approval
        return approval

    def is_current(self, approval: dict) -> bool:
        """策略修订或目录修订变化后，旧批准不再命中。"""
        return (
            approval["policy_revision"] == self.policy_revision
            and approval["catalog_revision"] == self.catalog_revision
        )

    def matches_constraints(self, approval: dict, *, target: dict, delivery: dict, scope_modes: list[str]) -> bool:
        constraints = approval["constraints"]
        allowed_modes = set(constraints.get("scope_relation_modes") or [])
        if allowed_modes and (not scope_modes or not set(scope_modes) <= allowed_modes):
            return False
        if target["kind"] not in constraints.get("target_kinds", []):
            return False
        if delivery["kind"] not in constraints.get("delivery_kinds", []):
            return False
        bound_targets = constraints.get("target_object_ids") or []
        if bound_targets and target["object_id"] not in bound_targets:
            return False
        bound_deliveries = constraints.get("delivery_object_ids") or []
        if bound_deliveries and delivery["object_id"] not in bound_deliveries:
            return False
        return True

    def active_approval(
        self,
        *,
        instance_id: str,
        capability_id: str,
        version: str,
        target: dict,
        delivery: dict,
        scope_modes: list[str],
    ) -> dict | None:
        for approval in self.approvals.values():
            if (
                approval["status"] != "ACTIVE"
                or approval["instance_id"] != str(instance_id)
                or approval["capability_id"] != capability_id
                or approval["capability_version"] != version
            ):
                continue
            if not self.is_current(approval):
                continue
            if self.matches_constraints(approval, target=target, delivery=delivery, scope_modes=scope_modes):
                return approval
        return None

    def stale_approval_exists(self, *, instance_id: str, capability_id: str) -> bool:
        """存在仍为 ACTIVE 但策略或目录已变化的批准；用于区分失效与从未批准。"""
        return any(
            approval["status"] == "ACTIVE"
            and approval["instance_id"] == str(instance_id)
            and approval["capability_id"] == capability_id
            and not self.is_current(approval)
            for approval in self.approvals.values()
        )

    def authorization(self, body: dict) -> dict:
        unattended = bool(body.get("unattended"))
        target = body.get("target") or {}
        delivery = body.get("delivery") or {}
        scope_modes = [str(mode) for mode in (body.get("scope_relation_modes") or [])]
        effective: list[dict] = []
        denied: list[dict] = []
        for item in body.get("declared_capabilities") or []:
            capability_id = str(item.get("capability_id") or "")
            version = str(item.get("version") or "")
            descriptor = _CAPABILITIES.get(capability_id)
            entry = {
                "capability_id": capability_id,
                "version": version,
                "required_confirmation_rules": list((descriptor or {}).get("required_confirmation_rules") or []),
                "risk": (descriptor or {}).get("risk", "medium"),
                "reversible": bool((descriptor or {}).get("reversible", False)),
                "unattended_policy": (descriptor or {}).get("unattended_policy", "forbidden"),
                "approval_id": None,
            }
            if descriptor is None:
                denied.append({"capability_id": capability_id, "version": version, "reason": "capability_unavailable"})
                continue
            if not unattended:
                effective.append(entry)
                continue
            if descriptor["unattended_policy"] == "forbidden":
                denied.append({"capability_id": capability_id, "version": version, "reason": "mandatory_confirmation"})
                continue
            approval = self.active_approval(
                instance_id=str(body.get("instance_id") or ""),
                capability_id=capability_id,
                version=version,
                target=target,
                delivery=delivery,
                scope_modes=scope_modes,
            )
            if approval is None:
                reason = (
                    "unattended_approval_invalid"
                    if self.stale_approval_exists(
                        instance_id=str(body.get("instance_id") or ""),
                        capability_id=capability_id,
                    )
                    else "unattended_not_approved"
                )
                denied.append({"capability_id": capability_id, "version": version, "reason": reason})
                continue
            effective.append({**entry, "approval_id": approval["approval_id"]})
        return {
            "schema_version": "plane-bot-authorization.v1",
            "catalog_revision": self.catalog_revision,
            "policy_revision": self.policy_revision,
            "instance_id": body.get("instance_id"),
            "effective_capabilities": effective,
            "denied": denied,
            "authorization_ref": f"auth-{len(effective)}-{int(unattended)}",
            "expires_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
            "authorized_at": datetime.now(UTC).isoformat(),
        }

    def approval_payload(self, approval: dict, *, admin: bool) -> dict:
        effective_status = approval["status"]
        if effective_status == "ACTIVE" and not self.is_current(approval):
            effective_status = "INVALID"
        payload = {
            "schema_version": "plane-bot-unattended-approval.v1",
            "approval_id": approval["approval_id"],
            "instance_id": approval["instance_id"],
            "capability_id": approval["capability_id"],
            "capability_version": approval["capability_version"],
            "status": approval["status"],
            "effective_status": effective_status,
            "revoked_at": approval["revoked_at"],
            "revoke_reason": approval["revoke_reason"],
        }
        if admin:
            payload.update(
                {
                    "policy_revision": approval["policy_revision"],
                    "catalog_revision": approval["catalog_revision"],
                    "constraints": approval["constraints"],
                    "approved_by": approval["approved_by"],
                    "approved_at": approval["approved_at"],
                    "revoked_by": approval["revoked_by"],
                }
            )
        return payload


class _PlaneHandler(BaseHTTPRequestHandler):
    state: _PlaneStubState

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
        return str(self.headers.get("X-Plane-User-ID") or "") == ADMIN_PLANE_USER

    def _path_parts(self) -> list[str]:
        return [part for part in self.path.split("?", 1)[0].split("/") if part]

    def do_GET(self):  # noqa: N802
        path = self.path.split("?", 1)[0]
        if path.endswith("/catalog/"):
            self._json(_catalog_payload())
            return
        if path.endswith("/unattended-approvals/"):
            query = self.path.split("?", 1)[1] if "?" in self.path else ""
            instance_id = ""
            for part in query.split("&"):
                if part.startswith("instance_id="):
                    instance_id = part.split("=", 1)[1]
            admin = self._is_admin()
            if not admin and not instance_id:
                self._json(
                    {"code": "bot_collaboration_admin_required", "message": "需要平台管理员", "details": {}}, 403
                )
                return
            with self.state.lock:
                approvals = [
                    self.state.approval_payload(approval, admin=admin)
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
            return
        parts = self._path_parts()
        if "proposals" in parts:
            proposal_id = parts[parts.index("proposals") + 1]
            with self.state.lock:
                proposal = self.state.proposals.get(proposal_id)
                if proposal is not None and self.state.tamper_unattended:
                    proposal = {**proposal, "unattended": not bool(proposal["unattended"])}
            if proposal is None:
                self._json({"code": "bot_collaboration_proposal_not_found"}, 404)
                return
            self._json(proposal)
            return
        self._json({"code": "not_found"}, 404)

    def do_POST(self):  # noqa: N802
        path = self.path.split("?", 1)[0]
        body = self._read()
        if path.endswith("/scopes/resolve/"):
            self._json(
                {
                    "schema_version": "plane-bot-scope-resolution.v1",
                    "resolver_version": "research-scope.v1",
                    "provider": "plane",
                    "relation_modes": ["responsible"],
                    "objects": [],
                    "truncated": False,
                    "next_cursor": None,
                    "policy_revision": "scope-policy",
                }
            )
            return
        if path.endswith("/targets/resolve/"):
            self._json(
                {
                    "schema_version": "plane-bot-target-resolution.v1",
                    "status": "resolved",
                    "kind": body.get("kind"),
                    "target": REPORT_TARGET,
                    "candidates": [{"ref": REPORT_TARGET}],
                    "truncated": False,
                    "policy_revision": "target-policy-m4c",
                }
            )
            return
        if path.endswith("/deliveries/resolve/"):
            self._json(
                {
                    "schema_version": "plane-bot-delivery-resolution.v1",
                    "status": "resolved",
                    "delivery": REPORT_DELIVERY,
                    "policy_revision": "delivery-policy-m4c",
                }
            )
            return
        if path.endswith("/authorize/"):
            with self.state.lock:
                self.state.authorize_calls += 1
                self._json(self.state.authorization(body))
            return
        if path.endswith("/unattended-approvals/"):
            if not self._is_admin():
                self._json(
                    {"code": "bot_collaboration_admin_required", "message": "需要平台管理员", "details": {}}, 403
                )
                return
            capability_id = str(body.get("capability_id") or "")
            descriptor = _CAPABILITIES.get(capability_id)
            if descriptor is None or descriptor["unattended_policy"] != "approval_required":
                self._json(
                    {"code": "bot_collaboration_unattended_forbidden", "message": "禁止无人值守", "details": {}}, 422
                )
                return
            approval = self.state.grant(
                capability_id,
                instance_id=str(body.get("instance_id") or ""),
                constraints=dict(body.get("constraints") or {}),
            )
            self._json(self.state.approval_payload(approval, admin=True), 201)
            return
        if path.endswith("/revoke/"):
            if not self._is_admin():
                self._json(
                    {"code": "bot_collaboration_admin_required", "message": "需要平台管理员", "details": {}}, 403
                )
                return
            parts = self._path_parts()
            try:
                approval_id = str(uuid.UUID(parts[parts.index("unattended-approvals") + 1]))
            except ValueError:
                self._json({"code": "bot_collaboration_approval_not_found"}, 404)
                return
            with self.state.lock:
                self.state.revoke_calls.append(approval_id)
                approval = self.state.approvals.get(approval_id)
                if approval is None:
                    self._json({"code": "bot_collaboration_approval_not_found"}, 404)
                    return
                approval.update(
                    {
                        "status": "REVOKED",
                        "revoked_by": ADMIN_PLANE_USER,
                        "revoked_at": datetime.now(UTC).isoformat(),
                        "revoke_reason": str(body.get("reason") or "管理员撤销")[:500],
                    }
                )
                payload = self.state.approval_payload(approval, admin=True)
            self._json(payload)
            return
        if path.endswith("/proposals/"):
            self._create_proposal(body)
            return
        if path.endswith("/execute/"):
            self._execute_proposal()
            return
        self._json({"code": "not_found"}, 404)

    def _create_proposal(self, body: dict) -> None:
        capability_id = str((body.get("capability") or {}).get("capability_id") or "")
        descriptor = _CAPABILITIES.get(capability_id)
        if descriptor is None:
            self._json({"code": "bot_collaboration_capability_unavailable"}, 422)
            return
        with self.state.lock:
            authorization = self.state.authorization(
                {
                    "instance_id": body.get("instance_id"),
                    "target": body.get("target"),
                    "delivery": body.get("delivery"),
                    "declared_capabilities": [body.get("capability")],
                    "unattended": bool(body.get("unattended")),
                    "scope_relation_modes": body.get("scope_relation_modes") or [],
                }
            )
        if not authorization["effective_capabilities"]:
            reason = authorization["denied"][0]["reason"]
            self._json(
                {
                    "code": "bot_collaboration_capability_denied",
                    "message": "未通过授权",
                    "details": {"reason": reason},
                },
                403,
            )
            return
        request_id = str(body.get("request_id") or "")
        with self.state.lock:
            self.state.created_requests.append(body)
            proposal_id = self.state.proposal_by_request.get(request_id)
            proposal = self.state.proposals.get(proposal_id) if proposal_id else None
            if proposal is None:
                proposal_id = str(uuid.uuid4())
                proposal = {
                    "schema_version": "plane-bot-proposal.v1",
                    "proposal_id": proposal_id,
                    "proposal_version": 1,
                    "instance_id": body.get("instance_id"),
                    "capability": body.get("capability"),
                    "action_key": descriptor["action_key"],
                    "target": body.get("target"),
                    "delivery": body.get("delivery"),
                    "input": body.get("input"),
                    "input_hash": collaboration_digest(body.get("input") or {}),
                    "diff": {"summary": f"{descriptor['title']}", "effects": {"reversible": descriptor["reversible"]}},
                    "policy_revision": self.state.policy_revision,
                    "catalog_revision": self.state.catalog_revision,
                    "required_confirmation_rules": list(descriptor["required_confirmation_rules"]),
                    "risk": descriptor["risk"],
                    "reversible": descriptor["reversible"],
                    "unattended": bool(body.get("unattended")),
                    "scope_relation_modes": body.get("scope_relation_modes") or [],
                    "expires_at": (datetime.now(UTC) + timedelta(minutes=15)).isoformat(),
                    "status": "PROPOSED",
                    "operation_id": None,
                    "result": {},
                    "failure": {},
                    "created_at": datetime.now(UTC).isoformat(),
                }
                self.state.proposals[proposal_id] = proposal
                self.state.proposal_by_request[request_id] = proposal_id
        self._json(proposal, 201)

    def _execute_proposal(self) -> None:
        parts = self._path_parts()
        proposal_id = parts[parts.index("proposals") + 1]
        with self.state.lock:
            self.state.execute_calls += 1
            proposal = self.state.proposals.get(proposal_id)
            if proposal is None:
                self._json({"code": "bot_collaboration_proposal_not_found"}, 404)
                return
            authorization = self.state.authorization(
                {
                    "instance_id": proposal["instance_id"],
                    "target": proposal["target"],
                    "delivery": proposal["delivery"],
                    "declared_capabilities": [proposal["capability"]],
                    "unattended": bool(proposal["unattended"]),
                    "scope_relation_modes": proposal.get("scope_relation_modes") or [],
                }
            )
            if not authorization["effective_capabilities"]:
                self._json(
                    {
                        "code": "bot_collaboration_capability_denied",
                        "message": "执行前复查未通过",
                        "details": {"reason": authorization["denied"][0]["reason"]},
                    },
                    403,
                )
                return
            committed = {
                **proposal,
                "status": "COMMITTED",
                "operation_id": str(uuid.uuid4()),
                "result": {
                    "operation_id": str(uuid.uuid4()),
                    "report_id": proposal["target"]["object_id"],
                    "status": "SAVED",
                    "target_version": "report-v2",
                },
            }
            self.state.proposals[proposal_id] = committed
        self._json(committed)


@asynccontextmanager
async def _plane_stub():
    state = _PlaneStubState()
    handler = type("M4CPlaneHandler", (_PlaneHandler,), {"state": state})
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield SimpleNamespace(url=f"http://127.0.0.1:{server.server_address[1]}", state=state)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


class _SessionManager:
    def __init__(self, factory):
        self.factory = factory

    @asynccontextmanager
    async def get_async_session_context(self):
        async with self.factory() as db:
            yield db


def _instance_row(*, instance_id: str, owner_uid: str) -> BotInstance:
    return BotInstance(
        id=instance_id,
        bot_slug="m4c-bot",
        manifest_revision="rev",
        manifest_snapshot={},
        visibility="personal",
        scope_key=f"user:{owner_uid}:{instance_id}",
        owner_uid=owner_uid,
        plane_workspace_id=WORKSPACE_ID,
        plane_workspace_key=WORKSPACE_ID,
        plane_workspace_slug="m4c",
        plane_ask_scope="",
        approval_mode="always_trust",
        status="ACTIVE",
        creation_request_id=f"create-{uuid.uuid4().hex}",
        creation_intent_hash="intent",
    )


@pytest_asyncio.fixture
async def approval_env(monkeypatch):
    schema = f"pytest_m4c_{uuid.uuid4().hex[:16]}"
    admin_engine = create_async_engine(os.environ["POSTGRES_URL"], pool_pre_ping=True)
    async with admin_engine.begin() as connection:
        await connection.execute(text(f'CREATE SCHEMA "{schema}"'))
    engine = create_async_engine(
        os.environ["POSTGRES_URL"],
        poolclass=NullPool,
        connect_args={"server_settings": {"search_path": schema}},
    )
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with _plane_stub() as stub:
        monkeypatch.setattr(
            bot_collaboration_client,
            "plane_config",
            PlaneConfig(plane_base_url=stub.url, plane_service_token="service-token-m4c"),
        )
        monkeypatch.setattr(bot_scheduler, "pg_manager", _SessionManager(factory))

        async def fake_fetch_bot_scopes(db, *, user, workspace_id, org_unit_ids=None):
            return {
                "schema_version": plane_bot_client.BOT_SCOPES_SCHEMA_VERSION,
                "workspace_id": str(workspace_id),
                "authority": {"is_main_pi": False, "is_research_admin": False, "is_workspace_admin": False},
                "is_research_member": True,
            }

        monkeypatch.setattr(plane_bot_client, "fetch_bot_scopes", fake_fetch_bot_scopes)
        uid = f"m4c-owner-{uuid.uuid4().hex[:10]}"
        admin_uid = f"m4c-admin-{uuid.uuid4().hex[:10]}"
        instance_id = str(uuid.uuid4())
        other_instance_id = str(uuid.uuid4())
        item_id = str(uuid.uuid4())
        run_id = str(uuid.uuid4())
        run_thread_id = f"thread-{uuid.uuid4().hex}"
        async with factory() as db:
            owner = User(username=uid, uid=uid, password_hash="unused", role="user")
            admin = User(username=admin_uid, uid=admin_uid, password_hash="unused", role="superadmin")
            db.add_all([owner, admin])
            await db.flush()
            for user, plane_user_id in ((owner, OWNER_PLANE_USER), (admin, ADMIN_PLANE_USER)):
                db.add(
                    PlaneAccountLink(
                        account_link_id=f"link-{uuid.uuid4().hex}",
                        plane_workspace_id=WORKSPACE_ID,
                        plane_user_id=plane_user_id,
                        synlora_user_id=user.id,
                        synlora_username=str(user.username),
                    )
                )
            instance = _instance_row(instance_id=instance_id, owner_uid=uid)
            db.add(instance)
            db.add(_instance_row(instance_id=other_instance_id, owner_uid=uid))
            db.add(
                Agent(
                    slug="m4c-bot",
                    backend_id="ChatbotAgent",
                    name="M4-C 协作 Bot",
                    description="M4-C 测试 Bot",
                    config_json={"context": {}, "bot": {"schema": "synlora-bot-manifest.v2"}},
                    share_config={
                        "version": 2,
                        "read_scope": {"access_level": "user", "department_ids": [], "user_uids": [uid]},
                        "manage_scope": None,
                    },
                    is_default=False,
                    is_subagent=False,
                    created_by=uid,
                    updated_by=uid,
                )
            )
            db.add(
                BotItem(
                    id=item_id,
                    instance_id=instance_id,
                    status="IN_PROGRESS",
                    source="SCHEDULE",
                    title="定时运行",
                    intent="保存周报草稿",
                    requester={"kind": "automation", "uid": uid},
                    evidence_refs=[],
                    creation_request_id=f"item-{uuid.uuid4().hex}",
                )
            )
            db.add(
                AgentRun(
                    id=run_id,
                    conversation_thread_id=run_thread_id,
                    runtime_scope_id=run_thread_id,
                    agent_slug="m4c-bot",
                    uid=uid,
                    status="running",
                    request_id=f"run-{uuid.uuid4().hex}",
                    source="bot",
                    channel="web",
                    origin_metadata={},
                    run_type="bot",
                    input_payload={},
                    token_usage={},
                )
            )
            await db.flush()
            thread = await bot_continuity_service.create_thread(
                db,
                instance=instance,
                owner_uid=uid,
                request_id=f"thread-{uuid.uuid4().hex}",
                title="自动化 Thread",
            )
            await bot_continuity_service.link_run(
                db,
                run_id=run_id,
                thread=thread,
                trigger_source="AUTOMATION",
            )
            await db.commit()
        namespace = SimpleNamespace(
            factory=factory,
            engine=engine,
            admin_engine=admin_engine,
            schema=schema,
            uid=uid,
            admin_uid=admin_uid,
            instance_id=instance_id,
            other_instance_id=other_instance_id,
            item_id=item_id,
            run_id=run_id,
            stub=stub,
        )
        try:
            yield namespace
        finally:
            await engine.dispose()
            async with admin_engine.begin() as connection:
                await connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
            await admin_engine.dispose()


def _bound_constraints(*, target: dict = REPORT_TARGET) -> dict:
    return {
        "scope_relation_modes": ["responsible"],
        "target_kinds": ["periodic_report"],
        "target_object_ids": [target["object_id"]],
        "delivery_kinds": ["DOMAIN_OBJECT"],
        "delivery_object_ids": [REPORT_DELIVERY["object_id"]],
    }


async def _prepare_contract(
    env,
    *,
    capabilities: list[str],
    unattended: bool = True,
    target: dict = REPORT_TARGET,
    run_id: str | None = None,
) -> BotRunContractRevision:
    async with env.factory() as db:
        user = await db.scalar(select(User).where(User.uid == env.uid))
        instance = await db.get(BotInstance, env.instance_id)
        prepared = await bot_run_contract_service.prepare_collaboration_contract(
            db,
            instance=instance,
            user=user,
            run_id=run_id or env.run_id,
            intent="保存周报草稿",
            collaboration={
                "target": target,
                "delivery": REPORT_DELIVERY,
                "declared_capabilities": [{"capability_id": item, "version": "1"} for item in capabilities],
                "unattended": unattended,
            },
        )
        row = await bot_run_contract_service.persist_prepared_contract(
            db,
            prepared=prepared,
            instance=instance,
            item_id=env.item_id,
        )
        await db.commit()
        return row


async def _create_proposal(env, *, capability_id: str, request_id: str) -> BotCollaborationProposal:
    async with env.factory() as db:
        user = await db.scalar(select(User).where(User.uid == env.uid))
        instance = await db.get(BotInstance, env.instance_id)
        item = await db.get(BotItem, env.item_id)
        return await bot_collaboration_service.create_proposal_for_run(
            db,
            instance=instance,
            item=item,
            user=user,
            run_id=env.run_id,
            capability_id=capability_id,
            capability_version="1",
            input_value={"body_markdown": "# 周报\n本周进展"},
            request_id=request_id,
        )


async def _stored_proposal(env) -> BotCollaborationProposal:
    async with env.factory() as db:
        row = await db.scalar(select(BotCollaborationProposal))
        assert row is not None
        return row


async def test_approved_prebound_command_auto_executes_without_human_decision(approval_env):
    """已批准且绑定预置目标的精确命令自动执行：没有人工决定，直接进入持久队列并提交。"""
    env = approval_env
    approval = env.stub.state.grant(SAVE_DRAFT, instance_id=env.instance_id, constraints=_bound_constraints())
    contract = await _prepare_contract(env, capabilities=[SAVE_DRAFT])
    assert contract.capability_descriptors[0]["execution_mode"] == "auto_execute"
    assert contract.capability_descriptors[0]["unattended_approval_id"] == approval["approval_id"]

    proposal = await _create_proposal(env, capability_id=SAVE_DRAFT, request_id="m4c-auto-1")
    assert proposal.status == "ACCEPTED"
    assert env.stub.state.created_requests[-1]["unattended"] is True

    async with env.factory() as db:
        attempt = await db.scalar(select(BotExecutionAttempt))
        call = await db.get(BotOutboxCall, f"execute_proposal:{proposal.id}")
        decisions = (await db.execute(select(BotDecision))).scalars().all()
        events = (
            (
                await db.execute(
                    select(BotItemEvent).where(BotItemEvent.item_id == env.item_id).order_by(BotItemEvent.created_at)
                )
            )
            .scalars()
            .all()
        )
    assert attempt is not None and attempt.status == "QUEUED"
    assert call is not None and call.kind == bot_collaboration_service.EXECUTE_PROPOSAL_CALL_KIND
    assert decisions == []
    accepted = [event for event in events if event.type == "item.proposal.accepted"]
    assert len(accepted) == 1
    assert accepted[0].payload["unattended"] is True
    assert accepted[0].payload["auto_execute"] is True
    assert accepted[0].payload["unattended_approval_id"] == approval["approval_id"]

    summary = await bot_scheduler.process_outbox_calls(limit=10)
    assert summary == {"processed": 1, "succeeded": 1, "failed": 0}
    assert env.stub.state.execute_calls == 1

    stored = await _stored_proposal(env)
    assert stored.status == "COMMITTED"
    assert stored.result["status"] == "SAVED"
    async with env.factory() as db:
        attempt = await db.scalar(select(BotExecutionAttempt))
    assert attempt.status == "COMMITTED"


async def test_unapproved_command_only_creates_proposal_for_human_decision(approval_env):
    """未获批准的写入命令只生成提案：契约不失败，提案等待人工决定后才执行。"""
    env = approval_env
    contract = await _prepare_contract(env, capabilities=[SAVE_DRAFT])
    assert contract.capability_descriptors[0]["execution_mode"] == "proposal_only"

    proposal = await _create_proposal(env, capability_id=SAVE_DRAFT, request_id="m4c-proposal-1")
    assert proposal.status == "PROPOSED"
    assert env.stub.state.created_requests[-1]["unattended"] is False

    async with env.factory() as db:
        assert await db.scalar(select(BotExecutionAttempt)) is None
        assert await db.scalar(select(BotOutboxCall)) is None
        decision = await db.scalar(select(BotDecision))
    assert decision is not None
    assert decision.status == "PENDING"
    assert decision.interaction_kind == "PROPOSAL"
    assert env.stub.state.execute_calls == 0

    async with env.factory() as db:
        user = await db.scalar(select(User).where(User.uid == env.uid))
        accepted = await bot_collaboration_service.accept_proposal(
            db,
            user=user,
            proposal_id=str(proposal.proposal_id),
            request_id="m4c-accept-1",
            proposal_version=1,
            confirmation_digest=proposal.confirmation_digest,
        )
    assert accepted["attempt"]["status"] == "QUEUED"
    assert await bot_scheduler.process_outbox_calls(limit=10) == {"processed": 1, "succeeded": 1, "failed": 0}
    assert (await _stored_proposal(env)).status == "COMMITTED"


async def test_mandatory_confirmation_command_is_never_unattended(approval_env):
    """需要强制确认的能力即使有人试图批准也不会进入无人值守自动执行。"""
    env = approval_env
    contract = await _prepare_contract(env, capabilities=[SUBMIT])
    assert contract.capability_descriptors[0]["execution_mode"] == "proposal_only"

    proposal = await _create_proposal(env, capability_id=SUBMIT, request_id="m4c-submit-1")
    assert proposal.status == "PROPOSED"
    assert proposal.required_rules == ["plane.report.submit.confirmation.v1"]
    assert env.stub.state.created_requests[-1]["unattended"] is False
    async with env.factory() as db:
        assert await db.scalar(select(BotExecutionAttempt)) is None

    async with env.factory() as db:
        user = await db.scalar(select(User).where(User.uid == env.uid))
        with pytest.raises(BotError) as missing_rules:
            await bot_collaboration_service.accept_proposal(
                db,
                user=user,
                proposal_id=str(proposal.proposal_id),
                request_id="m4c-submit-accept-1",
                proposal_version=1,
                confirmation_digest=proposal.confirmation_digest,
            )
    assert missing_rules.value.code == "bot_collaboration_confirmation_required"
    assert env.stub.state.execute_calls == 0


async def test_approval_bound_to_other_target_only_creates_proposal(approval_env):
    """批准绑定了其他目标时不命中：本次运行的精确命令只能生成提案。"""
    env = approval_env
    env.stub.state.grant(SAVE_DRAFT, instance_id=env.instance_id, constraints=_bound_constraints(target=OTHER_TARGET))
    contract = await _prepare_contract(env, capabilities=[SAVE_DRAFT])
    assert contract.capability_descriptors[0]["execution_mode"] == "proposal_only"

    proposal = await _create_proposal(env, capability_id=SAVE_DRAFT, request_id="m4c-other-target-1")
    assert proposal.status == "PROPOSED"
    assert env.stub.state.created_requests[-1]["unattended"] is False


async def test_approval_bound_to_other_capability_version_only_creates_proposal(approval_env):
    """批准绑定了其他能力版本时不命中：本次运行的精确命令只能生成提案。"""
    env = approval_env
    env.stub.state.grant(
        SAVE_DRAFT,
        instance_id=env.instance_id,
        constraints=_bound_constraints(),
        capability_version="2",
    )
    contract = await _prepare_contract(env, capabilities=[SAVE_DRAFT])
    assert contract.capability_descriptors[0]["execution_mode"] == "proposal_only"

    proposal = await _create_proposal(env, capability_id=SAVE_DRAFT, request_id="m4c-other-version-1")
    assert proposal.status == "PROPOSED"
    assert env.stub.state.created_requests[-1]["unattended"] is False


async def test_revoked_approval_stops_auto_execution_and_next_run_is_proposal_only(approval_env):
    """撤销后旧契约不能再自动执行，下一次运行的契约收敛为只生成提案。"""
    env = approval_env
    approval = env.stub.state.grant(SAVE_DRAFT, instance_id=env.instance_id, constraints=_bound_constraints())
    contract = await _prepare_contract(env, capabilities=[SAVE_DRAFT])
    assert contract.capability_descriptors[0]["execution_mode"] == "auto_execute"

    async with env.factory() as db:
        admin = await db.scalar(select(User).where(User.uid == env.admin_uid))
        revoked = await bot_service.revoke_instance_unattended_approval(
            db,
            user=admin,
            instance_id=env.instance_id,
            approval_id=approval["approval_id"],
            payload={"reason": "不再允许自动保存"},
        )
    assert revoked["status"] == "REVOKED"
    assert revoked["revoke_reason"] == "不再允许自动保存"

    with pytest.raises(BotError) as denied:
        await _create_proposal(env, capability_id=SAVE_DRAFT, request_id="m4c-revoked-1")
    assert denied.value.code == "bot_collaboration_capability_denied"
    assert denied.value.details["reason"] == "unattended_not_approved"
    async with env.factory() as db:
        assert await db.scalar(select(BotCollaborationProposal)) is None
        assert await db.scalar(select(BotExecutionAttempt)) is None
    assert env.stub.state.execute_calls == 0

    next_contract = await _prepare_contract(env, capabilities=[SAVE_DRAFT], run_id=str(uuid.uuid4()))
    assert next_contract.capability_descriptors[0]["execution_mode"] == "proposal_only"


async def test_revoked_approval_after_enqueue_terminates_attempt_without_write(approval_env):
    """提案已按批准自动入队后撤销批准：执行前复查被拒，执行尝试终止且没有写入。"""
    env = approval_env
    approval = env.stub.state.grant(SAVE_DRAFT, instance_id=env.instance_id, constraints=_bound_constraints())
    await _prepare_contract(env, capabilities=[SAVE_DRAFT])
    proposal = await _create_proposal(env, capability_id=SAVE_DRAFT, request_id="m4c-revoked-after-enqueue-1")
    assert proposal.status == "ACCEPTED"

    async with env.factory() as db:
        admin = await db.scalar(select(User).where(User.uid == env.admin_uid))
        revoked = await bot_service.revoke_instance_unattended_approval(
            db,
            user=admin,
            instance_id=env.instance_id,
            approval_id=approval["approval_id"],
            payload={"reason": "入队后撤销"},
        )
    assert revoked["status"] == "REVOKED"

    summary = await bot_scheduler.process_outbox_calls(limit=10)
    assert summary == {"processed": 1, "succeeded": 1, "failed": 0}
    assert env.stub.state.execute_calls == 1
    async with env.factory() as db:
        assert await db.scalar(select(BotOutboxCall)) is None
        attempt = await db.scalar(select(BotExecutionAttempt))
        assert attempt.status == "FAILED"
        assert attempt.last_error == "bot_collaboration_capability_denied"
    stored = await _stored_proposal(env)
    assert stored.status == "FAILED"
    assert stored.failure["code"] == "bot_collaboration_capability_denied"


async def test_approval_granted_after_contract_does_not_enable_auto_execution(approval_env):
    """运行开始后才出现的批准不改变已冻结契约的执行方式。"""
    env = approval_env
    contract = await _prepare_contract(env, capabilities=[SAVE_DRAFT])
    assert contract.capability_descriptors[0]["execution_mode"] == "proposal_only"
    env.stub.state.grant(SAVE_DRAFT, instance_id=env.instance_id, constraints=_bound_constraints())

    proposal = await _create_proposal(env, capability_id=SAVE_DRAFT, request_id="m4c-late-approval-1")
    assert proposal.status == "PROPOSED"
    assert env.stub.state.created_requests[-1]["unattended"] is False
    async with env.factory() as db:
        assert await db.scalar(select(BotExecutionAttempt)) is None


async def test_legacy_contract_revision_keeps_context_and_requires_human_decision(approval_env):
    """旧契约修订没有执行方式标注：沿用原无人值守上下文，但仍需人工决定才能执行。"""
    env = approval_env
    env.stub.state.grant(SAVE_DRAFT, instance_id=env.instance_id, constraints=_bound_constraints())
    contract = await _prepare_contract(env, capabilities=[SAVE_DRAFT])
    async with env.factory() as db:
        row = await db.get(BotRunContractRevision, contract.id)
        row.capability_descriptors = [
            {key: value for key, value in spec.items() if key not in {"execution_mode", "unattended_approval_id"}}
            for spec in row.capability_descriptors
        ]
        await db.commit()

    proposal = await _create_proposal(env, capability_id=SAVE_DRAFT, request_id="m4c-legacy-1")
    assert proposal.status == "PROPOSED"
    assert env.stub.state.created_requests[-1]["unattended"] is True
    async with env.factory() as db:
        assert await db.scalar(select(BotExecutionAttempt)) is None
        decision = await db.scalar(select(BotDecision))
    assert decision is not None and decision.status == "PENDING"

    async with env.factory() as db:
        user = await db.scalar(select(User).where(User.uid == env.uid))
        accepted = await bot_collaboration_service.accept_proposal(
            db,
            user=user,
            proposal_id=str(proposal.proposal_id),
            request_id="m4c-legacy-accept-1",
            proposal_version=1,
            confirmation_digest=proposal.confirmation_digest,
        )
    assert accepted["attempt"]["status"] == "QUEUED"
    assert await bot_scheduler.process_outbox_calls(limit=10) == {"processed": 1, "succeeded": 1, "failed": 0}
    assert (await _stored_proposal(env)).status == "COMMITTED"
    async with env.factory() as db:
        accepted_event = await db.scalar(select(BotItemEvent).where(BotItemEvent.type == "item.proposal.accepted"))
    # 旧修订沿用无人值守上下文，但由人工接受：时间线不能把它显示成自动执行。
    assert accepted_event.payload["unattended"] is True
    assert accepted_event.payload["auto_execute"] is False
    assert "unattended_approval_id" not in accepted_event.payload


async def test_approval_scope_modes_outside_run_scope_only_creates_proposal(approval_env):
    """批准允许的范围关系不包含本次运行的关系时不命中，精确命令只能生成提案。"""
    env = approval_env
    env.stub.state.grant(
        SAVE_DRAFT,
        instance_id=env.instance_id,
        constraints={**_bound_constraints(), "scope_relation_modes": ["mentor"]},
    )
    contract = await _prepare_contract(env, capabilities=[SAVE_DRAFT])
    assert contract.capability_descriptors[0]["execution_mode"] == "proposal_only"

    proposal = await _create_proposal(env, capability_id=SAVE_DRAFT, request_id="m4c-scope-modes-1")
    assert proposal.status == "PROPOSED"
    assert env.stub.state.created_requests[-1]["unattended"] is False


async def test_stale_approval_after_policy_change_only_creates_proposal(approval_env):
    """策略修订变化后旧批准失效：新运行只生成提案，目录里显示为已失效。"""
    env = approval_env
    env.stub.state.grant(SAVE_DRAFT, instance_id=env.instance_id, constraints=_bound_constraints())
    env.stub.state.policy_revision = "policy-m4c-2"
    contract = await _prepare_contract(env, capabilities=[SAVE_DRAFT])
    assert contract.capability_descriptors[0]["execution_mode"] == "proposal_only"

    proposal = await _create_proposal(env, capability_id=SAVE_DRAFT, request_id="m4c-stale-1")
    assert proposal.status == "PROPOSED"
    async with env.factory() as db:
        owner = await db.scalar(select(User).where(User.uid == env.uid))
        listed = await bot_service.list_instance_unattended_approvals(db, user=owner, instance_id=env.instance_id)
    assert listed["approvals"][0]["effective_status"] == "INVALID"


async def test_tampered_unattended_context_fails_closed(approval_env):
    """Plane 返回的无人值守上下文与契约标注不一致时，接受入口失败关闭。"""
    env = approval_env
    await _prepare_contract(env, capabilities=[SAVE_DRAFT])
    proposal = await _create_proposal(env, capability_id=SAVE_DRAFT, request_id="m4c-tamper-1")
    assert proposal.status == "PROPOSED"
    env.stub.state.tamper_unattended = True

    async with env.factory() as db:
        user = await db.scalar(select(User).where(User.uid == env.uid))
        with pytest.raises(BotError) as rejected:
            await bot_collaboration_service.accept_proposal(
                db,
                user=user,
                proposal_id=str(proposal.proposal_id),
                request_id="m4c-tamper-accept-1",
                proposal_version=1,
                confirmation_digest=proposal.confirmation_digest,
            )
    assert rejected.value.code == "bot_collaboration_target_changed"
    async with env.factory() as db:
        assert await db.scalar(select(BotExecutionAttempt)) is None
        stored = await db.scalar(select(BotCollaborationProposal))
    assert stored.status == "INVALID"
    assert env.stub.state.execute_calls == 0


@pytest.mark.parametrize(
    "collaboration",
    [
        {
            "target": REPORT_TARGET,
            "delivery": REPORT_DELIVERY,
            "declared_capabilities": [{"capability_id": SAVE_DRAFT, "version": "1"}],
            "unattended": True,
        },
        {
            "delivery": {
                "provider": "synlora",
                "kind": "THREAD_ARTIFACT",
                "object_id": "thread-1",
                "version": "1",
            },
            "unattended": True,
        },
    ],
)
async def test_manual_run_cannot_declare_unattended(approval_env, collaboration):
    """人工派发不能声明无人值守：自动执行只属于预绑定目标与交付的自动化运行。"""
    env = approval_env
    env.stub.state.grant(SAVE_DRAFT, instance_id=env.instance_id, constraints=_bound_constraints())
    async with env.factory() as db:
        user = await db.scalar(select(User).where(User.uid == env.uid))
        instance = await db.get(BotInstance, env.instance_id)
        item = await db.get(BotItem, env.item_id)
        agent = await db.scalar(select(Agent).where(Agent.slug == "m4c-bot"))
        with pytest.raises(BotStartFailed) as failed:
            await bot_service._start_run_for_item(
                db,
                instance=instance,
                item=item,
                agent=agent,
                run_uid=str(user.uid),
                kind="dispatch",
                request_id="m4c-manual-unattended-1",
                envelope={"task": "bot", "params": {}, "context": {}},
                collaboration=collaboration,
            )
    assert failed.value.code == "bot_collaboration_invalid_request"
    assert env.stub.state.authorize_calls == 0
    async with env.factory() as db:
        item = await db.get(BotItem, env.item_id)
        assert item.start_error_code == "bot_collaboration_invalid_request"
        assert await db.scalar(select(BotRunContractRevision)) is None
        assert await db.scalar(select(BotExecutionAttempt)) is None


async def test_governance_lists_status_for_owner_and_admin_creates_and_revokes(approval_env):
    """启用者只读批准状态；平台管理员创建与撤销，约束原样交给 Plane。"""
    env = approval_env
    async with env.factory() as db:
        owner = await db.scalar(select(User).where(User.uid == env.uid))
        admin = await db.scalar(select(User).where(User.uid == env.admin_uid))
        empty = await bot_service.list_instance_unattended_approvals(db, user=owner, instance_id=env.instance_id)
        created = await bot_service.create_instance_unattended_approval(
            db,
            user=admin,
            instance_id=env.instance_id,
            payload={
                "request_id": "m4c-approval-create-1",
                "capability_id": SAVE_DRAFT,
                "capability_version": "1",
                "constraints": _bound_constraints(),
            },
        )
        owner_view = await bot_service.list_instance_unattended_approvals(db, user=owner, instance_id=env.instance_id)
        admin_view = await bot_service.list_instance_unattended_approvals(db, user=admin, instance_id=env.instance_id)
        revoked = await bot_service.revoke_instance_unattended_approval(
            db,
            user=admin,
            instance_id=env.instance_id,
            approval_id=created["approval_id"].upper(),
            payload={"reason": "范围调整"},
        )

    assert empty == {"schema_version": "plane-bot-unattended-approval.v1", "can_manage": False, "approvals": []}
    assert created["status"] == "ACTIVE"
    assert created["constraints"]["target_object_ids"] == [REPORT_TARGET["object_id"]]
    assert owner_view["can_manage"] is False
    assert "constraints" not in owner_view["approvals"][0]
    assert admin_view["can_manage"] is True
    assert admin_view["approvals"][0]["approved_by"] == ADMIN_PLANE_USER
    assert revoked["status"] == "REVOKED"
    assert env.stub.state.revoke_calls == [created["approval_id"]]


async def test_governance_rejects_owner_approval_and_cross_instance_revoke(approval_env):
    """启用者不能创建或撤销批准；实例入口不会撤销其他实例的批准。"""
    env = approval_env
    foreign = env.stub.state.grant(
        SAVE_DRAFT,
        instance_id=env.other_instance_id,
        constraints=_bound_constraints(),
    )
    async with env.factory() as db:
        owner = await db.scalar(select(User).where(User.uid == env.uid))
        admin = await db.scalar(select(User).where(User.uid == env.admin_uid))
        with pytest.raises(BotError) as owner_create:
            await bot_service.create_instance_unattended_approval(
                db,
                user=owner,
                instance_id=env.instance_id,
                payload={
                    "request_id": "m4c-owner-create-1",
                    "capability_id": SAVE_DRAFT,
                    "capability_version": "1",
                    "constraints": _bound_constraints(),
                },
            )
        with pytest.raises(BotError) as unknown_field:
            await bot_service.create_instance_unattended_approval(
                db,
                user=admin,
                instance_id=env.instance_id,
                payload={
                    "request_id": "m4c-unknown-field-1",
                    "capability_id": SAVE_DRAFT,
                    "capability_version": "1",
                    "constraints": _bound_constraints(),
                    "mcp_token": "secret",
                },
            )
        with pytest.raises(BotError) as cross_instance:
            await bot_service.revoke_instance_unattended_approval(
                db,
                user=admin,
                instance_id=env.instance_id,
                approval_id=foreign["approval_id"],
                payload={"reason": "误操作"},
            )
        with pytest.raises(BotError) as malformed_id:
            await bot_service.revoke_instance_unattended_approval(
                db,
                user=admin,
                instance_id=env.instance_id,
                approval_id="not-a-uuid",
                payload={"reason": "误操作"},
            )
        with pytest.raises(BotError) as unknown_revoke_field:
            await bot_service.revoke_instance_unattended_approval(
                db,
                user=admin,
                instance_id=env.instance_id,
                approval_id=foreign["approval_id"],
                payload={"reason": "误操作", "mcp_token": "secret"},
            )

    assert owner_create.value.code == "bot_forbidden"
    assert unknown_field.value.code == "bot_collaboration_invalid_request"
    assert cross_instance.value.code == "bot_collaboration_approval_not_found"
    assert malformed_id.value.code == "bot_collaboration_invalid_request"
    assert unknown_revoke_field.value.code == "bot_collaboration_invalid_request"
    assert env.stub.state.revoke_calls == []
    assert env.stub.state.approvals[foreign["approval_id"]]["status"] == "ACTIVE"
