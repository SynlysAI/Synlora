"""M3 协作运行契约、提案接受与持久执行的真实 PostgreSQL/HTTP 集成测试。"""

from __future__ import annotations

import asyncio
import hashlib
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
from yuxi.repositories.bot_repository import BotRepository
from yuxi.services import (
    agent_run_service,
    bot_collaboration_client,
    bot_collaboration_service,
    bot_run_contract_service,
    bot_run_service,
    bot_scheduler,
    bot_service,
    plane_bot_client,
)
from yuxi.services.bot_capability_runtime import CAPABILITY_ADAPTERS, CONFIRMATION_RULE_BINDINGS
from yuxi.services.bot_errors import BotError
from yuxi.services.plane_auth_service import PlaneConfig
from yuxi.storage.postgres.manager import BUSINESS_SCHEMA_VERSION, PostgresManager
from yuxi.storage.postgres.models_business import (
    Agent,
    AgentRun,
    Base,
    BotCollaborationProposal,
    BotExecutionAttempt,
    BotInstance,
    BotItem,
    BotItemEvent,
    BotOutboxCall,
    BotRunContractRevision,
    PlaneAccountLink,
    User,
)
from yuxi.utils.datetime_utils import utc_now_naive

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


WORKSPACE_ID = "ws-m3"
PROPOSAL_ID = "11111111-1111-4111-8111-111111111111"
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


def _input_digest(value: dict) -> str:
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode()).hexdigest()


def _catalog_payload() -> dict:
    return {
        "schema_version": "plane-bot-capability-catalog.v1",
        "catalog_revision": "catalog-m3",
        "workspace_id": WORKSPACE_ID,
        "can_approve_unattended": False,
        "workspace_member": True,
        "capabilities": [
            {
                "capability_id": "plane.report.submit",
                "version": "1",
                "provider": "plane",
                "protocol_version": 1,
                "title": "提交周报",
                "description": "提交本人周报。",
                "action_key": "report.submit",
                "input_schema": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["body_markdown"],
                    "properties": {"body_markdown": {"type": "string", "minLength": 1, "maxLength": 500}},
                },
                "target_kinds": ["periodic_report"],
                "delivery_kinds": ["DOMAIN_OBJECT"],
                "required_confirmation_rules": ["plane.report.submit.confirmation.v1"],
                "risk": "high",
                "reversible": False,
                "unattended_policy": "forbidden",
                "lifecycle": "active",
                "policy_id": "plane.weekly-report.v1",
            }
        ],
    }


class _PlaneStubState:
    def __init__(self):
        self.policy_revision = "policy-m3"
        self.create_leak = False
        self.execute_mode = "normal"
        self.get_mode = "normal"
        self.execute_calls = 0
        self.authorization_calls = 0
        self.created_requests: list[dict] = []
        self.proposal: dict | None = None
        self.proposals: dict[str, dict] = {}
        self.proposal_by_request: dict[str, str] = {}
        self.authorization_mode = "normal"
        self.execute_tamper = ""
        self.execute_gate: threading.Event | None = None
        self.execute_entered = threading.Event()
        self.lock = threading.Lock()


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

    def do_GET(self):  # noqa: N802
        path = self.path.split("?", 1)[0]
        if path.endswith("/catalog/"):
            self._json(_catalog_payload())
            return
        if "/proposals/" in path:
            parts = [part for part in path.split("/") if part]
            proposal_id = parts[parts.index("proposals") + 1] if "proposals" in parts else ""
            with self.state.lock:
                proposal = self.state.proposals.get(proposal_id) or self.state.proposal
                mode = self.state.get_mode
            if proposal is None:
                self._json({"code": "bot_collaboration_proposal_not_found"}, 404)
                return
            response = dict(proposal)
            if mode == "changed":
                response["proposal_version"] = 2
            elif mode == "expired":
                response["status"] = "EXPIRED"
            self._json(response)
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
                    "relation_modes": ["responsible", "mentor"],
                    "objects": [
                        {
                            "provider": "plane",
                            "kind": "research_chain",
                            "object_id": "chain-m3",
                            "version": "chain-v1",
                            "reasons": ["responsible"],
                        }
                    ],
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
                    "policy_revision": "target-policy-m3",
                }
            )
            return
        if path.endswith("/deliveries/resolve/"):
            self._json(
                {
                    "schema_version": "plane-bot-delivery-resolution.v1",
                    "status": "resolved",
                    "delivery": REPORT_DELIVERY,
                    "policy_revision": "delivery-policy-m3",
                }
            )
            return
        if path.endswith("/authorize/"):
            with self.state.lock:
                self.state.authorization_calls += 1
                policy_revision = self.state.policy_revision
                authorization_mode = self.state.authorization_mode
                if authorization_mode == "delivery_unavailable_once":
                    if self.state.authorization_calls == 1:
                        authorization_mode = "delivery_unavailable"
                    else:
                        authorization_mode = "normal"
            declared = body.get("declared_capabilities") or []
            effective = [
                {
                    "capability_id": item["capability_id"],
                    "version": item["version"],
                    "required_confirmation_rules": ["plane.report.submit.confirmation.v1"],
                    "risk": "high",
                    "reversible": False,
                    "unattended_policy": "forbidden",
                    "approval_id": None,
                }
                for item in declared
            ]
            denied = []
            if authorization_mode == "delivery_unavailable":
                effective = []
                denied = [
                    {
                        "capability_id": item["capability_id"],
                        "version": item["version"],
                        "reason": "delivery_unavailable",
                    }
                    for item in declared
                ]
            elif authorization_mode == "permission_denied":
                effective = []
                denied = [
                    {
                        "capability_id": item["capability_id"],
                        "version": item["version"],
                        "reason": "domain_permission_denied",
                    }
                    for item in declared
                ]
            self._json(
                {
                    "schema_version": "plane-bot-authorization.v1",
                    "catalog_revision": "catalog-m3",
                    "policy_revision": policy_revision,
                    "instance_id": body.get("instance_id"),
                    "effective_capabilities": effective,
                    "denied": denied,
                    "authorization_ref": "auth-m3",
                    "expires_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
                    "authorized_at": datetime.now(UTC).isoformat(),
                }
            )
            return
        if path.endswith("/proposals/"):
            with self.state.lock:
                self.state.created_requests.append(body)
                request_id = str(body.get("request_id") or "")
                existing_id = self.state.proposal_by_request.get(request_id)
                proposal = self.state.proposals.get(existing_id) if existing_id else None
                if proposal is None:
                    proposal_id = (
                        PROPOSAL_ID
                        if not self.state.proposals
                        else str(uuid.uuid5(uuid.NAMESPACE_URL, f"synlora-m3:{request_id}"))
                    )
                    proposal = {
                        "schema_version": "plane-bot-proposal.v1",
                        "proposal_id": proposal_id,
                        "proposal_version": 1,
                        "instance_id": body.get("instance_id"),
                        "capability": body.get("capability"),
                        "action_key": "report.submit",
                        "target": body.get("target"),
                        "delivery": body.get("delivery"),
                        "input": body.get("input"),
                        "input_hash": _input_digest(body.get("input") or {}),
                        "diff": {
                            "summary": "提交本人周报",
                            "effects": {"changes_status_to": "SUBMITTED", "reversible": False},
                        },
                        "policy_revision": self.state.policy_revision,
                        "catalog_revision": "catalog-m3",
                        "required_confirmation_rules": ["plane.report.submit.confirmation.v1"],
                        "risk": "high",
                        "reversible": False,
                        "unattended": body.get("unattended"),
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
                if self.state.create_leak:
                    proposal = dict(proposal)
                    proposal["mcp_token"] = "top-secret-token"
                self.state.proposal = proposal
            self._json(proposal, 201)
            return
        if path.endswith("/execute/"):
            gate = self.state.execute_gate
            if gate is not None:
                self.state.execute_entered.set()
                gate.wait(timeout=5)
            with self.state.lock:
                self.state.execute_calls += 1
                mode = self.state.execute_mode
                parts = [part for part in path.split("/") if part]
                proposal_id = parts[parts.index("proposals") + 1] if "proposals" in parts else ""
                proposal = self.state.proposals.get(proposal_id) or self.state.proposal
                if mode == "busy_once" and self.state.execute_calls == 1:
                    self._json({"code": "bot_collaboration_delivery_busy"}, 503)
                    return
                if mode == "permission_denied":
                    self._json({"code": "bot_collaboration_capability_denied"}, 403)
                    return
                if proposal is None:
                    self._json({"code": "bot_collaboration_proposal_not_found"}, 404)
                    return
                result = {
                    "operation_id": "33333333-3333-4333-8333-333333333333",
                    "report_id": REPORT_TARGET["object_id"],
                    "status": "SUBMITTED",
                    "snapshot_version": 1,
                    "target_version": "report-v2",
                    "delivery": {
                        "provider": "plane",
                        "kind": "DOMAIN_OBJECT",
                        "object_id": REPORT_TARGET["object_id"],
                        "version": "report-v2",
                    },
                    "committed_at": datetime.now(UTC).isoformat(),
                }
                committed = {
                    **proposal,
                    "status": "COMMITTED",
                    "operation_id": result["operation_id"],
                    "result": result,
                }
                self.state.proposals[str(committed["proposal_id"])] = committed
                self.state.proposal = committed
                response = dict(committed)
                tamper = self.state.execute_tamper
                if tamper == "proposal_version":
                    response["proposal_version"] = 99
                elif tamper == "target":
                    response["target"] = {**response["target"], "version": "tampered-version"}
                elif tamper == "delivery":
                    response["delivery"] = {**response["delivery"], "version": "tampered-version"}
                elif tamper == "input":
                    changed = {**response["input"], "body_markdown": "被篡改的正文"}
                    response["input"] = changed
                    response["input_hash"] = _input_digest(changed)
                elif tamper == "rules":
                    response["required_confirmation_rules"] = ["tampered.rule.v1"]
            self._json(response)
            return
        self._json({"code": "not_found"}, 404)


@asynccontextmanager
async def _plane_stub():
    state = _PlaneStubState()
    handler = type("M3PlaneHandler", (_PlaneHandler,), {"state": state})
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


@pytest_asyncio.fixture
async def m3_env(monkeypatch):
    schema = f"pytest_m3_{uuid.uuid4().hex[:16]}"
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
            PlaneConfig(plane_base_url=stub.url, plane_service_token="service-token-m3"),
        )
        manager = _SessionManager(factory)
        monkeypatch.setattr(bot_scheduler, "pg_manager", manager)
        uid = f"m3-user-{uuid.uuid4().hex[:10]}"
        instance_id = str(uuid.uuid4())
        item_id = str(uuid.uuid4())
        async with factory() as db:
            user = User(username=uid, uid=uid, password_hash="unused", role="user")
            db.add(user)
            await db.flush()
            db.add(
                PlaneAccountLink(
                    account_link_id=f"link-{uuid.uuid4().hex}",
                    plane_workspace_id=WORKSPACE_ID,
                    plane_user_id="plane-user-m3",
                    synlora_user_id=user.id,
                    synlora_username=uid,
                )
            )
            db.add(
                BotInstance(
                    id=instance_id,
                    bot_slug="m3-bot",
                    manifest_revision="rev",
                    manifest_snapshot={},
                    visibility="personal",
                    scope_key=f"user:{uid}",
                    owner_uid=uid,
                    plane_workspace_id=WORKSPACE_ID,
                    plane_workspace_key=WORKSPACE_ID,
                    plane_workspace_slug="m3",
                    plane_ask_scope="",
                    approval_mode="always_trust",
                    status="ACTIVE",
                    creation_request_id=f"create-{uuid.uuid4().hex}",
                    creation_intent_hash="intent",
                )
            )
            db.add(
                Agent(
                    slug="m3-bot",
                    backend_id="ChatbotAgent",
                    name="M3 协作 Bot",
                    description="M3 测试 Bot",
                    config_json={
                        "context": {},
                        "bot": {
                            "schema": "synlora-bot-manifest.v2",
                            "purpose": "提交本人周报。",
                            "avatar": {"kind": "builtin", "key": "research-rabbit"},
                            "category": "research",
                            "surfaces": ["dispatch"],
                            "capabilities": {
                                "roles": ["research.weekly_report"],
                                "requires_tools": ["research.read"],
                                "result_kind": "report",
                            },
                        },
                    },
                    share_config={
                        "version": 2,
                        "read_scope": {
                            "access_level": "user",
                            "department_ids": [],
                            "user_uids": [uid],
                        },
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
                    source="DISPATCH",
                    title="提交周报",
                    intent="提交本人周报",
                    requester={"kind": "user", "uid": uid},
                    evidence_refs=[],
                    creation_request_id=f"item-{uuid.uuid4().hex}",
                )
            )
            await db.flush()
            await BotRepository(db).append_event(
                item_id=item_id,
                instance_id=instance_id,
                event_type="item.created",
                payload={"params": {"action": "submit"}},
                source_key=f"test:item-created:{item_id}",
            )
            await db.commit()
        namespace = SimpleNamespace(
            factory=factory,
            engine=engine,
            admin_engine=admin_engine,
            schema=schema,
            uid=uid,
            instance_id=instance_id,
            item_id=item_id,
            run_id=str(uuid.uuid4()),
            stub=stub,
        )
        try:
            yield namespace
        finally:
            await engine.dispose()
            async with admin_engine.begin() as connection:
                await connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
            await admin_engine.dispose()


async def _prepare_contract(env) -> BotRunContractRevision:
    async with env.factory() as db:
        user = await db.scalar(select(User).where(User.uid == env.uid))
        instance = await db.get(BotInstance, env.instance_id)
        prepared = await bot_run_contract_service.prepare_collaboration_contract(
            db,
            instance=instance,
            user=user,
            run_id=env.run_id,
            intent="提交本人周报",
            collaboration={
                "target": REPORT_TARGET,
                "delivery": REPORT_DELIVERY,
                "declared_capabilities": [{"capability_id": "plane.report.submit", "version": "1"}],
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


async def _create_proposal(env) -> BotCollaborationProposal:
    await _prepare_contract(env)
    async with env.factory() as db:
        user = await db.scalar(select(User).where(User.uid == env.uid))
        instance = await db.get(BotInstance, env.instance_id)
        item = await db.get(BotItem, env.item_id)
        row = await bot_collaboration_service.create_proposal_for_run(
            db,
            instance=instance,
            item=item,
            user=user,
            run_id=env.run_id,
            capability_id="plane.report.submit",
            capability_version="1",
            input_value={"body_markdown": "# 周报\n本周进展"},
            request_id="create-report-proposal-1",
        )
        return row


async def test_contract_proposal_accept_execute_once_and_credentials_absent(m3_env):
    proposal = await _create_proposal(m3_env)
    assert proposal.status == "PROPOSED"
    assert proposal.required_rules == ["plane.report.submit.confirmation.v1"]
    async with m3_env.factory() as db:
        user = await db.scalar(select(User).where(User.uid == m3_env.uid))
        listed = await bot_collaboration_service.list_instance_proposals(
            db,
            user=user,
            instance_id=m3_env.instance_id,
        )
        assert [item["proposal_id"] for item in listed] == [PROPOSAL_ID]
        assert listed[0]["can_accept"] is True
    assert m3_env.stub.state.created_requests[-1]["capability"] == {
        "capability_id": "plane.report.submit",
        "version": "1",
    }

    async with m3_env.factory() as db:
        user = await db.scalar(select(User).where(User.uid == m3_env.uid))
        with pytest.raises(BotError) as required:
            await bot_collaboration_service.accept_proposal(
                db,
                user=user,
                proposal_id=PROPOSAL_ID,
                request_id="accept-without-rule-1",
                proposal_version=1,
                confirmation_digest=proposal.confirmation_digest,
            )
        assert required.value.code == "bot_collaboration_confirmation_required"
        assert (await db.scalar(select(BotExecutionAttempt))) is None

    async with m3_env.factory() as db:
        user = await db.scalar(select(User).where(User.uid == m3_env.uid))
        accepted = await bot_collaboration_service.accept_proposal(
            db,
            user=user,
            proposal_id=PROPOSAL_ID,
            request_id="accept-with-rule-1",
            proposal_version=1,
            confirmation_digest=proposal.confirmation_digest,
            confirmed_rules=["plane.report.submit.confirmation.v1"],
        )
        assert accepted["attempt"]["status"] == "QUEUED"
        assert accepted["proposal"]["status"] == "ACCEPTED"

    duplicate = await _accept_existing(m3_env, proposal.confirmation_digest)
    assert duplicate["attempt"]["attempt_id"] == accepted["attempt"]["attempt_id"]

    summary = await bot_scheduler.process_outbox_calls(limit=10)
    assert summary == {"processed": 1, "succeeded": 1, "failed": 0}
    assert m3_env.stub.state.execute_calls == 1
    assert await bot_scheduler.process_outbox_calls(limit=10) == {
        "processed": 0,
        "succeeded": 0,
        "failed": 0,
    }
    assert m3_env.stub.state.execute_calls == 1

    async with m3_env.factory() as db:
        stored = await db.scalar(
            select(BotCollaborationProposal).where(BotCollaborationProposal.proposal_id == PROPOSAL_ID)
        )
        attempt = await db.scalar(select(BotExecutionAttempt))
        assert stored.status == "COMMITTED"
        assert stored.result["status"] == "SUBMITTED"
        assert attempt.status == "COMMITTED"
        state_dump = json.dumps(
            {
                "diff": stored.diff,
                "result": stored.result,
                "confirmation": stored.confirmation_digest,
                "descriptor": [
                    row.contract_payload for row in (await db.execute(select(BotRunContractRevision))).scalars().all()
                ],
            },
            ensure_ascii=False,
        )
        assert "service-token-m3" not in state_dump
        assert "mcp_token" not in state_dump
        assert "cookie" not in state_dump.lower()
        assert "/home/" not in state_dump


async def test_report_submit_requires_explicit_submit_action(m3_env):
    await _prepare_contract(m3_env)
    async with m3_env.factory() as db:
        event = await db.scalar(
            select(BotItemEvent).where(
                BotItemEvent.item_id == m3_env.item_id,
                BotItemEvent.type == "item.created",
            )
        )
        event.payload = {"params": {"action": "save_draft"}}
        await db.commit()

    async with m3_env.factory() as db:
        user = await db.scalar(select(User).where(User.uid == m3_env.uid))
        instance = await db.get(BotInstance, m3_env.instance_id)
        item = await db.get(BotItem, m3_env.item_id)
        with pytest.raises(BotError) as denied:
            await bot_collaboration_service.create_proposal_for_run(
                db,
                instance=instance,
                item=item,
                user=user,
                run_id=m3_env.run_id,
                capability_id="plane.report.submit",
                capability_version="1",
                input_value={"body_markdown": "# 周报\n本周进展"},
                request_id="draft-action-submit-denied",
            )
        assert denied.value.code == "bot_collaboration_capability_denied"
    assert m3_env.stub.state.created_requests == []

    async with m3_env.factory() as db:
        event = await db.scalar(
            select(BotItemEvent).where(
                BotItemEvent.item_id == m3_env.item_id,
                BotItemEvent.type == "item.created",
            )
        )
        event.payload = {"params": {}}
        await db.commit()
    async with m3_env.factory() as db:
        user = await db.scalar(select(User).where(User.uid == m3_env.uid))
        instance = await db.get(BotInstance, m3_env.instance_id)
        item = await db.get(BotItem, m3_env.item_id)
        with pytest.raises(BotError) as missing_action:
            await bot_collaboration_service.create_proposal_for_run(
                db,
                instance=instance,
                item=item,
                user=user,
                run_id=m3_env.run_id,
                capability_id="plane.report.submit",
                capability_version="1",
                input_value={"body_markdown": "# 周报\n本周进展"},
                request_id="missing-action-submit-denied",
            )
        assert missing_action.value.code == "bot_collaboration_capability_denied"

    async with m3_env.factory() as db:
        event = await db.scalar(
            select(BotItemEvent).where(
                BotItemEvent.item_id == m3_env.item_id,
                BotItemEvent.type == "item.created",
            )
        )
        await db.delete(event)
        await db.commit()
    async with m3_env.factory() as db:
        user = await db.scalar(select(User).where(User.uid == m3_env.uid))
        instance = await db.get(BotInstance, m3_env.instance_id)
        item = await db.get(BotItem, m3_env.item_id)
        with pytest.raises(BotError) as missing_event:
            await bot_collaboration_service.create_proposal_for_run(
                db,
                instance=instance,
                item=item,
                user=user,
                run_id=m3_env.run_id,
                capability_id="plane.report.submit",
                capability_version="1",
                input_value={"body_markdown": "# 周报\n本周进展"},
                request_id="missing-event-submit-denied",
            )
        assert missing_event.value.code == "bot_collaboration_capability_denied"
    assert m3_env.stub.state.created_requests == []

    async with m3_env.factory() as db:
        await BotRepository(db).append_event(
            item_id=m3_env.item_id,
            instance_id=m3_env.instance_id,
            event_type="item.created",
            payload={"params": {"action": "submit"}},
            source_key="test:report-submit:explicit-submit",
        )
        await db.commit()
    async with m3_env.factory() as db:
        user = await db.scalar(select(User).where(User.uid == m3_env.uid))
        instance = await db.get(BotInstance, m3_env.instance_id)
        item = await db.get(BotItem, m3_env.item_id)
        proposal = await bot_collaboration_service.create_proposal_for_run(
            db,
            instance=instance,
            item=item,
            user=user,
            run_id=m3_env.run_id,
            capability_id="plane.report.submit",
            capability_version="1",
            input_value={"body_markdown": "# 周报\n本周进展"},
            request_id="explicit-submit-allowed",
        )
        assert proposal.status == "PROPOSED"


async def _accept_existing(env, confirmation_digest: str) -> dict:
    async with env.factory() as db:
        user = await db.scalar(select(User).where(User.uid == env.uid))
        return await bot_collaboration_service.accept_proposal(
            db,
            user=user,
            proposal_id=PROPOSAL_ID,
            request_id="accept-with-rule-retry",
            proposal_version=1,
            confirmation_digest=confirmation_digest,
            confirmed_rules=["plane.report.submit.confirmation.v1"],
        )


async def test_concurrent_accept_creates_one_attempt(m3_env):
    proposal = await _create_proposal(m3_env)

    async def accept_once(request_id: str):
        async with m3_env.factory() as db:
            user = await db.scalar(select(User).where(User.uid == m3_env.uid))
            return await bot_collaboration_service.accept_proposal(
                db,
                user=user,
                proposal_id=PROPOSAL_ID,
                request_id=request_id,
                proposal_version=1,
                confirmation_digest=proposal.confirmation_digest,
                confirmed_rules=["plane.report.submit.confirmation.v1"],
            )

    first, second = await asyncio.gather(accept_once("concurrent-accept-a"), accept_once("concurrent-accept-b"))
    assert first["attempt"]["attempt_id"] == second["attempt"]["attempt_id"]
    async with m3_env.factory() as db:
        assert len(list((await db.execute(select(BotExecutionAttempt))).scalars().all())) == 1
        assert len(list((await db.execute(select(BotOutboxCall))).scalars().all())) == 1


async def test_proposal_creation_replay_returns_same_reference(m3_env):
    first = await _create_proposal(m3_env)
    async with m3_env.factory() as db:
        user = await db.scalar(select(User).where(User.uid == m3_env.uid))
        instance = await db.get(BotInstance, m3_env.instance_id)
        item = await db.get(BotItem, m3_env.item_id)
        second = await bot_collaboration_service.create_proposal_for_run(
            db,
            instance=instance,
            item=item,
            user=user,
            run_id=m3_env.run_id,
            capability_id="plane.report.submit",
            capability_version="1",
            input_value={"body_markdown": "# 周报\n本周进展"},
            request_id="create-report-proposal-1",
        )
        rows = list(
            (
                await db.execute(
                    select(BotCollaborationProposal).where(BotCollaborationProposal.proposal_id == PROPOSAL_ID)
                )
            ).scalars()
        )
        assert first.id == second.id
        assert len(rows) == 1


async def test_concurrent_proposal_creation_returns_same_reference(m3_env, monkeypatch):
    await _prepare_contract(m3_env)
    from yuxi.repositories.bot_collaboration_repository import BotCollaborationRepository

    original_get = BotCollaborationRepository.get_proposal_by_plane_id
    seen: set[int] = set()
    both_ready = asyncio.Event()

    async def gated_get(self, workspace_id, proposal_id, **kwargs):
        first_lookup = id(self) not in seen
        seen.add(id(self))
        existing = await original_get(self, workspace_id, proposal_id, **kwargs)
        if first_lookup:
            if len(seen) == 2:
                both_ready.set()
            await both_ready.wait()
        return existing

    monkeypatch.setattr(BotCollaborationRepository, "get_proposal_by_plane_id", gated_get)

    async def create_once():
        async with m3_env.factory() as db:
            user = await db.scalar(select(User).where(User.uid == m3_env.uid))
            instance = await db.get(BotInstance, m3_env.instance_id)
            item = await db.get(BotItem, m3_env.item_id)
            return await bot_collaboration_service.create_proposal_for_run(
                db,
                instance=instance,
                item=item,
                user=user,
                run_id=m3_env.run_id,
                capability_id="plane.report.submit",
                capability_version="1",
                input_value={"body_markdown": "# 周报\n本周进展"},
            )

    first, second = await asyncio.gather(create_once(), create_once())
    assert first.id == second.id
    assert first.proposal_id == second.proposal_id == PROPOSAL_ID
    async with m3_env.factory() as db:
        rows = list((await db.scalars(select(BotCollaborationProposal))).all())
        assert len(rows) == 1


async def test_transient_capacity_queues_then_recovers(m3_env):
    proposal = await _create_proposal(m3_env)
    m3_env.stub.state.execute_mode = "busy_once"
    async with m3_env.factory() as db:
        user = await db.scalar(select(User).where(User.uid == m3_env.uid))
        await bot_collaboration_service.accept_proposal(
            db,
            user=user,
            proposal_id=PROPOSAL_ID,
            request_id="accept-busy-1",
            proposal_version=1,
            confirmation_digest=proposal.confirmation_digest,
            confirmed_rules=["plane.report.submit.confirmation.v1"],
        )
    first = await bot_scheduler.process_outbox_calls(limit=10)
    assert first == {"processed": 1, "succeeded": 0, "failed": 1}
    async with m3_env.factory() as db:
        attempt = await db.scalar(select(BotExecutionAttempt))
        assert attempt.status == "QUEUED"
        assert attempt.last_error == "bot_collaboration_delivery_busy"
        call = await db.scalar(select(BotOutboxCall))
        assert call is not None
        call.next_attempt_at = utc_now_naive()
        await db.commit()

    second = await bot_scheduler.process_outbox_calls(limit=10)
    assert second == {"processed": 1, "succeeded": 1, "failed": 0}
    assert m3_env.stub.state.execute_calls == 2


async def test_permission_denial_terminates_without_retry(m3_env):
    proposal = await _create_proposal(m3_env)
    m3_env.stub.state.execute_mode = "permission_denied"
    async with m3_env.factory() as db:
        user = await db.scalar(select(User).where(User.uid == m3_env.uid))
        await bot_collaboration_service.accept_proposal(
            db,
            user=user,
            proposal_id=PROPOSAL_ID,
            request_id="accept-denied-1",
            proposal_version=1,
            confirmation_digest=proposal.confirmation_digest,
            confirmed_rules=["plane.report.submit.confirmation.v1"],
        )
    denied = await bot_scheduler.process_outbox_calls(limit=10)
    assert denied == {"processed": 1, "succeeded": 1, "failed": 0}
    async with m3_env.factory() as db:
        assert (await db.scalar(select(BotOutboxCall))) is None
        attempt = await db.scalar(select(BotExecutionAttempt))
        assert attempt.status == "FAILED"
        stored = await db.scalar(
            select(BotCollaborationProposal).where(BotCollaborationProposal.proposal_id == PROPOSAL_ID)
        )
        assert stored.status == "FAILED"


async def test_expired_worker_lease_is_recovered_once(m3_env):
    proposal = await _create_proposal(m3_env)
    async with m3_env.factory() as db:
        user = await db.scalar(select(User).where(User.uid == m3_env.uid))
        await bot_collaboration_service.accept_proposal(
            db,
            user=user,
            proposal_id=PROPOSAL_ID,
            request_id="accept-stale-lease-1",
            proposal_version=1,
            confirmation_digest=proposal.confirmation_digest,
            confirmed_rules=["plane.report.submit.confirmation.v1"],
        )
        attempt = await db.scalar(select(BotExecutionAttempt))
        attempt.status = "RUNNING"
        attempt.lease_owner = "dead-worker"
        attempt.lease_expires_at = utc_now_naive() - timedelta(seconds=1)
        await db.commit()

    summary = await bot_scheduler.process_outbox_calls(limit=10)
    assert summary == {"processed": 1, "succeeded": 1, "failed": 0}
    assert m3_env.stub.state.execute_calls == 1
    async with m3_env.factory() as db:
        attempt = await db.scalar(select(BotExecutionAttempt))
        assert attempt.status == "COMMITTED"


async def test_cancel_waits_for_inflight_execution_and_does_not_rewrite_commit(m3_env):
    proposal = await _create_proposal(m3_env)
    async with m3_env.factory() as db:
        user = await db.scalar(select(User).where(User.uid == m3_env.uid))
        await bot_collaboration_service.accept_proposal(
            db,
            user=user,
            proposal_id=PROPOSAL_ID,
            request_id="accept-inflight-cancel-1",
            proposal_version=1,
            confirmation_digest=proposal.confirmation_digest,
            confirmed_rules=["plane.report.submit.confirmation.v1"],
        )
    m3_env.stub.state.execute_gate = threading.Event()

    async def cancel_after_start():
        async with m3_env.factory() as db:
            count = await bot_collaboration_service.cancel_pending_proposals(db, run_id=m3_env.run_id)
            await db.commit()
            return count

    worker = asyncio.create_task(bot_scheduler.process_outbox_calls(limit=10))
    await asyncio.to_thread(m3_env.stub.state.execute_entered.wait, 5)
    cancellation = asyncio.create_task(cancel_after_start())
    await asyncio.sleep(0.2)
    assert cancellation.done() is False
    m3_env.stub.state.execute_gate.set()
    assert await worker == {"processed": 1, "succeeded": 1, "failed": 0}
    assert await cancellation == 0
    assert m3_env.stub.state.execute_calls == 1
    async with m3_env.factory() as db:
        attempt = await db.scalar(select(BotExecutionAttempt))
        stored = await db.scalar(
            select(BotCollaborationProposal).where(BotCollaborationProposal.proposal_id == PROPOSAL_ID)
        )
        assert attempt.status == "COMMITTED"
        assert stored.status == "COMMITTED"


async def test_cancel_during_transient_execution_does_not_resurrect_call(m3_env):
    proposal = await _create_proposal(m3_env)
    async with m3_env.factory() as db:
        user = await db.scalar(select(User).where(User.uid == m3_env.uid))
        await bot_collaboration_service.accept_proposal(
            db,
            user=user,
            proposal_id=PROPOSAL_ID,
            request_id="accept-transient-cancel-1",
            proposal_version=1,
            confirmation_digest=proposal.confirmation_digest,
            confirmed_rules=["plane.report.submit.confirmation.v1"],
        )
    m3_env.stub.state.execute_mode = "busy_once"
    m3_env.stub.state.execute_gate = threading.Event()

    async def cancel_after_start():
        async with m3_env.factory() as db:
            count = await bot_collaboration_service.cancel_pending_proposals(db, run_id=m3_env.run_id)
            await db.commit()
            return count

    worker = asyncio.create_task(bot_scheduler.process_outbox_calls(limit=10))
    await asyncio.to_thread(m3_env.stub.state.execute_entered.wait, 5)
    cancellation = asyncio.create_task(cancel_after_start())
    await asyncio.sleep(0.2)
    assert cancellation.done() is False
    m3_env.stub.state.execute_gate.set()

    summary = await worker
    assert summary["processed"] == 1
    assert await cancellation == 1
    assert m3_env.stub.state.execute_calls == 1
    async with m3_env.factory() as db:
        attempt = await db.scalar(select(BotExecutionAttempt))
        stored = await db.scalar(
            select(BotCollaborationProposal).where(BotCollaborationProposal.proposal_id == PROPOSAL_ID)
        )
        assert attempt.status == "CANCELLED"
        assert stored.status == "CANCELLED"
        assert (await db.scalar(select(BotOutboxCall))) is None
        events = list((await db.scalars(select(BotItemEvent).where(BotItemEvent.item_id == m3_env.item_id))).all())
        assert any(event.type == "item.proposal.cancelled" for event in events)


async def test_new_contract_revision_invalidates_queued_proposal(m3_env):
    proposal = await _create_proposal(m3_env)
    async with m3_env.factory() as db:
        user = await db.scalar(select(User).where(User.uid == m3_env.uid))
        await bot_collaboration_service.accept_proposal(
            db,
            user=user,
            proposal_id=PROPOSAL_ID,
            request_id="accept-then-revise-1",
            proposal_version=1,
            confirmation_digest=proposal.confirmation_digest,
            confirmed_rules=["plane.report.submit.confirmation.v1"],
        )
        instance = await db.get(BotInstance, m3_env.instance_id)
        await bot_run_contract_service.revise_collaboration_contract(
            db,
            instance=instance,
            user=user,
            run_id=m3_env.run_id,
            collaboration={
                "intent": "在修订后提交周报",
                "target": REPORT_TARGET,
                "delivery": REPORT_DELIVERY,
                "declared_capabilities": [{"capability_id": "plane.report.submit", "version": "1"}],
            },
        )
        await db.commit()

    summary = await bot_scheduler.process_outbox_calls(limit=10)
    assert summary == {"processed": 1, "succeeded": 1, "failed": 0}
    assert m3_env.stub.state.execute_calls == 0
    async with m3_env.factory() as db:
        attempt = await db.scalar(select(BotExecutionAttempt))
        stored = await db.scalar(
            select(BotCollaborationProposal).where(BotCollaborationProposal.proposal_id == PROPOSAL_ID)
        )
        assert attempt.status == "FAILED"
        assert stored.status == "INVALID"


async def test_cancelled_proposal_never_executes_after_recovery(m3_env):
    proposal = await _create_proposal(m3_env)
    async with m3_env.factory() as db:
        user = await db.scalar(select(User).where(User.uid == m3_env.uid))
        await bot_collaboration_service.accept_proposal(
            db,
            user=user,
            proposal_id=PROPOSAL_ID,
            request_id="accept-cancel-1",
            proposal_version=1,
            confirmation_digest=proposal.confirmation_digest,
            confirmed_rules=["plane.report.submit.confirmation.v1"],
        )
        cancelled = await bot_collaboration_service.cancel_pending_proposals(db, run_id=m3_env.run_id)
        await db.commit()
        assert cancelled == 1
        assert await db.scalar(select(BotOutboxCall)) is None
    async with m3_env.factory() as db:
        assert await bot_collaboration_service.recover_pending_executions(db, run_id=m3_env.run_id) == 0
    assert await bot_scheduler.process_outbox_calls(limit=10) == {
        "processed": 0,
        "succeeded": 0,
        "failed": 0,
    }
    assert m3_env.stub.state.execute_calls == 0


async def test_target_changed_and_leaked_response_fail_closed(m3_env):
    proposal = await _create_proposal(m3_env)
    m3_env.stub.state.get_mode = "changed"
    async with m3_env.factory() as db:
        user = await db.scalar(select(User).where(User.uid == m3_env.uid))
        with pytest.raises(BotError) as changed:
            await bot_collaboration_service.accept_proposal(
                db,
                user=user,
                proposal_id=PROPOSAL_ID,
                request_id="accept-changed-1",
                proposal_version=1,
                confirmation_digest=proposal.confirmation_digest,
                confirmed_rules=["plane.report.submit.confirmation.v1"],
            )
        assert changed.value.code == "bot_collaboration_target_changed"
        assert (await db.scalar(select(BotExecutionAttempt))) is None

    async with m3_env.factory() as db:
        user = await db.scalar(select(User).where(User.uid == m3_env.uid))
        instance = await db.get(BotInstance, m3_env.instance_id)
        item = await db.get(BotItem, m3_env.item_id)
        m3_env.stub.state.create_leak = True
        with pytest.raises(BotError) as leaked:
            await bot_collaboration_service.create_proposal_for_run(
                db,
                instance=instance,
                item=item,
                user=user,
                run_id=m3_env.run_id,
                capability_id="plane.report.submit",
                capability_version="1",
                input_value={"body_markdown": "另一份周报"},
                request_id="create-leak-proposal-1",
            )
        assert leaked.value.code == "bot_collaboration_proposal_invalid"


async def test_accept_requires_binding_and_rechecks_contract_expiry(m3_env):
    proposal = await _create_proposal(m3_env)
    async with m3_env.factory() as db:
        user = await db.scalar(select(User).where(User.uid == m3_env.uid))
        with pytest.raises(BotError) as missing_binding:
            await bot_collaboration_service.accept_proposal(
                db,
                user=user,
                proposal_id=PROPOSAL_ID,
                request_id="accept-missing-binding-1",
            )
        assert missing_binding.value.code == "bot_collaboration_confirmation_required"
        with pytest.raises(BotError) as missing_rules:
            await bot_collaboration_service.accept_proposal(
                db,
                user=user,
                proposal_id=PROPOSAL_ID,
                request_id="accept-missing-rules-1",
                proposal_version=1,
                confirmation_digest=proposal.confirmation_digest,
                confirmed_rules=[],
            )
        assert missing_rules.value.code == "bot_collaboration_confirmation_required"
        assert missing_rules.value.details["required_rules"] == ["plane.report.submit.confirmation.v1"]
        contract = await db.scalar(
            select(BotRunContractRevision)
            .where(BotRunContractRevision.run_id == m3_env.run_id)
            .order_by(BotRunContractRevision.revision.desc())
            .limit(1)
        )
        contract.expires_at = utc_now_naive() - timedelta(seconds=1)
        await db.commit()
        with pytest.raises(BotError) as expired:
            await bot_collaboration_service.accept_proposal(
                db,
                user=user,
                proposal_id=PROPOSAL_ID,
                request_id="accept-expired-contract-1",
                proposal_version=1,
                confirmation_digest=proposal.confirmation_digest,
                confirmed_rules=["plane.report.submit.confirmation.v1"],
            )
        assert expired.value.code == "bot_collaboration_proposal_expired"
        assert (await db.scalar(select(BotExecutionAttempt))) is None


async def test_contract_appends_revision_without_mutating_old(m3_env):
    first = await _prepare_contract(m3_env)
    old_payload = dict(first.contract_payload)
    m3_env.stub.state.policy_revision = "policy-m3-revised"
    async with m3_env.factory() as db:
        user = await db.scalar(select(User).where(User.uid == m3_env.uid))
        instance = await db.get(BotInstance, m3_env.instance_id)
        second = await bot_run_contract_service.revise_collaboration_contract(
            db,
            instance=instance,
            user=user,
            run_id=m3_env.run_id,
            collaboration={
                "intent": "按新范围提交周报",
                "target": REPORT_TARGET,
                "delivery": REPORT_DELIVERY,
                "declared_capabilities": [{"capability_id": "plane.report.submit", "version": "1"}],
            },
        )
        unchanged = await bot_run_contract_service.revise_collaboration_contract(
            db,
            instance=instance,
            user=user,
            run_id=m3_env.run_id,
            collaboration={
                "intent": "按新范围提交周报",
                "target": REPORT_TARGET,
                "delivery": REPORT_DELIVERY,
                "declared_capabilities": [{"capability_id": "plane.report.submit", "version": "1"}],
            },
        )
        await db.commit()
        revisions = await bot_run_contract_service.get_run_contract(db, run_id=m3_env.run_id)
        first_reloaded = await db.scalar(
            select(BotRunContractRevision).where(
                BotRunContractRevision.run_id == m3_env.run_id,
                BotRunContractRevision.revision == 1,
            )
        )
        assert second.revision == 2
        assert unchanged.revision == 2
        assert first_reloaded.contract_payload == old_payload
        assert [item["revision"] for item in revisions["revisions"]] == [2, 1]
        assert revisions["latest"]["policy_revision"] == "policy-m3-revised"


async def test_business_v27_migration_creates_collaboration_tables(m3_env):
    manager = object.__new__(PostgresManager)
    PostgresManager.__init__(manager)
    manager.async_engine = m3_env.engine
    manager._initialized = True
    await manager.create_schema_version_table()
    async with m3_env.engine.begin() as connection:
        for table in ("bot_execution_attempts", "bot_collaboration_proposals", "bot_run_contract_revisions"):
            await connection.execute(text(f"DROP TABLE IF EXISTS {table} CASCADE"))
    await manager.record_schema_version("business", 26)

    await manager.upgrade_bot_collaboration_schema()
    await manager.upgrade_bot_collaboration_schema()
    await manager.upgrade_bot_continuity_schema()
    await manager.upgrade_bot_continuity_schema()
    await manager.upgrade_bot_automation_schema()
    await manager.upgrade_bot_automation_schema()

    async with m3_env.engine.connect() as connection:
        tables = set(
            (
                await connection.execute(
                    text("SELECT table_name FROM information_schema.tables WHERE table_schema = current_schema()")
                )
            ).scalars()
        )
        assert {"bot_execution_attempts", "bot_collaboration_proposals", "bot_run_contract_revisions"} <= tables
        version = await connection.scalar(text("SELECT version FROM yuxi_schema_migrations WHERE domain = 'business'"))
        assert version == BUSINESS_SCHEMA_VERSION


def _patch_dispatch_runtime(monkeypatch, tmp_path):
    """替换派发链路的外部模型、队列与凭据写入，保留真实数据库事务。"""
    grant_calls: list[str] = []

    async def fake_authorize_run(*_args, **_kwargs):
        grant_calls.append("authorize_run")
        return {
            "run_grant_id": "grant-m3",
            "expires_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
            "plane_mcp": {
                "url": "http://127.0.0.1:9999/api/mcp/",
                "connection_id": "conn-m3",
                "allowed_tools": ["plane_get_context"],
            },
            "weekly_report": {
                "url": "http://127.0.0.1:9999/weekly-report-agent/mcp/",
                "grant_id": "weekly-grant-m3",
                "token": "pwr_m3_test",
                "allowed_actions": ["read_reports"],
                "allowed_tools": ["get_weekly_report_context"],
            },
            "research_context": {"schema_version": "agent-context.v3"},
        }

    async def fake_run_config(_mode, _requested, _agent, _backend, db=None, uid=None):
        return "test/model", "always_trust"

    async def fake_enqueue(_run_id):
        return None

    async def fake_store_token(*_args, **_kwargs):
        return None

    monkeypatch.setattr(plane_bot_client, "authorize_run", fake_authorize_run)
    monkeypatch.setattr(agent_run_service, "resolve_agent_run_config", fake_run_config)
    monkeypatch.setattr(agent_run_service, "enqueue_agent_run", fake_enqueue)
    monkeypatch.setattr(bot_run_service, "store_plane_mcp_token", fake_store_token)
    monkeypatch.setattr(bot_run_service, "store_plane_weekly_report_token", fake_store_token)
    monkeypatch.setenv("YUXI_USER_DATA_DIR", str(tmp_path))
    return grant_calls


async def test_dispatch_prepares_run_contract_and_worker_context(m3_env, monkeypatch, tmp_path):
    _patch_dispatch_runtime(monkeypatch, tmp_path)

    async with m3_env.factory() as db:
        user = await db.scalar(select(User).where(User.uid == m3_env.uid))
        instance = await db.get(BotInstance, m3_env.instance_id)
        item = await bot_service.dispatch(
            db,
            user=user,
            instance=instance,
            intent="提交本人周报",
            request_id="dispatch-collaboration-1",
            collaboration={
                "target": REPORT_TARGET,
                "delivery": REPORT_DELIVERY,
                "declared_capabilities": [{"capability_id": "plane.report.submit", "version": "1"}],
            },
        )
        assert item.status == "IN_PROGRESS"
        assert item.run_id
        run = await db.get(AgentRun, item.run_id)
        assert run.origin_metadata["bot"]["collaboration"]["required"] is True
        assert run.input_payload["tool_approval_mode"] == "always_trust"
        contract = await bot_run_contract_service.load_contract_runtime_context(
            db,
            run_id=str(run.id),
        )
        assert contract["capability_descriptors"][0]["name"] == "plane_capability_plane_report_submit_v1"
        assert contract["installed_rules"][0]["rule_id"] == "plane.report.submit.confirmation.v1"
        assert "service-token-m3" not in json.dumps(run.origin_metadata)
        assert "mcp_token" not in json.dumps(run.origin_metadata)
        assert "api/mcp" not in json.dumps(run.origin_metadata)
        assert "weekly-report-agent/mcp" not in json.dumps(run.origin_metadata)
        assert "cookie" not in json.dumps(run.origin_metadata).lower()
        assert "/home/" not in json.dumps(run.origin_metadata)


@pytest.mark.parametrize("tamper", ["proposal_version", "target", "delivery", "input", "rules"])
async def test_execution_response_tamper_fails_closed(m3_env, tamper):
    proposal = await _create_proposal(m3_env)
    async with m3_env.factory() as db:
        user = await db.scalar(select(User).where(User.uid == m3_env.uid))
        await bot_collaboration_service.accept_proposal(
            db,
            user=user,
            proposal_id=PROPOSAL_ID,
            request_id=f"accept-tamper-{tamper}",
            proposal_version=1,
            confirmation_digest=proposal.confirmation_digest,
            confirmed_rules=["plane.report.submit.confirmation.v1"],
        )
    m3_env.stub.state.execute_tamper = tamper

    summary = await bot_scheduler.process_outbox_calls(limit=10)

    assert summary == {"processed": 1, "succeeded": 1, "failed": 0}
    assert m3_env.stub.state.execute_calls == 1
    async with m3_env.factory() as db:
        attempt = await db.scalar(select(BotExecutionAttempt))
        stored = await db.scalar(
            select(BotCollaborationProposal).where(BotCollaborationProposal.proposal_id == PROPOSAL_ID)
        )
        events = list((await db.scalars(select(BotItemEvent).where(BotItemEvent.item_id == m3_env.item_id))).all())
        assert attempt.status == "FAILED"
        assert stored.status == "INVALID"
        assert stored.failure["code"] in {
            "bot_collaboration_target_changed",
            "bot_collaboration_proposal_invalid",
        }
        assert not any(event.type == "item.proposal.executed" for event in events)


async def test_failed_proposal_is_not_rewritten_by_reject_or_cancel(m3_env):
    proposal = await _create_proposal(m3_env)
    async with m3_env.factory() as db:
        user = await db.scalar(select(User).where(User.uid == m3_env.uid))
        await bot_collaboration_service.accept_proposal(
            db,
            user=user,
            proposal_id=PROPOSAL_ID,
            request_id="accept-terminal-failure-1",
            proposal_version=1,
            confirmation_digest=proposal.confirmation_digest,
            confirmed_rules=["plane.report.submit.confirmation.v1"],
        )
    m3_env.stub.state.execute_mode = "permission_denied"
    await bot_scheduler.process_outbox_calls(limit=10)

    async with m3_env.factory() as db:
        stored = await db.scalar(
            select(BotCollaborationProposal).where(BotCollaborationProposal.proposal_id == PROPOSAL_ID)
        )
        assert stored.status == "FAILED"
        before_failure = dict(stored.failure)
        before_updated_at = stored.updated_at
        attempt = await db.scalar(select(BotExecutionAttempt))
        assert attempt.status == "FAILED"
        before_events = len(
            list((await db.scalars(select(BotItemEvent).where(BotItemEvent.item_id == m3_env.item_id))).all())
        )

    async with m3_env.factory() as db:
        user = await db.scalar(select(User).where(User.uid == m3_env.uid))
        with pytest.raises(BotError) as rejected:
            await bot_collaboration_service.reject_proposal(
                db,
                user=user,
                proposal_id=PROPOSAL_ID,
                request_id="reject-terminal-failure-1",
            )
        assert rejected.value.code == "bot_collaboration_proposal_not_executable"

    async with m3_env.factory() as db:
        assert await bot_collaboration_service.cancel_pending_proposals(db, run_id=m3_env.run_id) == 0
        await db.commit()

    async with m3_env.factory() as db:
        stored = await db.scalar(
            select(BotCollaborationProposal).where(BotCollaborationProposal.proposal_id == PROPOSAL_ID)
        )
        attempt = await db.scalar(select(BotExecutionAttempt))
        after_events = len(
            list((await db.scalars(select(BotItemEvent).where(BotItemEvent.item_id == m3_env.item_id))).all())
        )
        assert stored.status == "FAILED"
        assert stored.failure == before_failure
        assert stored.updated_at == before_updated_at
        assert attempt.status == "FAILED"
        assert after_events == before_events


async def test_revised_contract_allows_new_proposal_for_same_input(m3_env):
    first = await _create_proposal(m3_env)
    first_request_id = m3_env.stub.state.created_requests[0]["request_id"]
    m3_env.stub.state.policy_revision = "policy-m3-revised"
    async with m3_env.factory() as db:
        user = await db.scalar(select(User).where(User.uid == m3_env.uid))
        instance = await db.get(BotInstance, m3_env.instance_id)
        revised = await bot_run_contract_service.revise_collaboration_contract(
            db,
            instance=instance,
            user=user,
            run_id=m3_env.run_id,
            collaboration={
                "intent": "按修订后的契约提交周报",
                "target": REPORT_TARGET,
                "delivery": REPORT_DELIVERY,
                "declared_capabilities": [{"capability_id": "plane.report.submit", "version": "1"}],
            },
        )
        await db.commit()
        assert revised.revision == 2

    async with m3_env.factory() as db:
        user = await db.scalar(select(User).where(User.uid == m3_env.uid))
        instance = await db.get(BotInstance, m3_env.instance_id)
        item = await db.get(BotItem, m3_env.item_id)
        second = await bot_collaboration_service.create_proposal_for_run(
            db,
            instance=instance,
            item=item,
            user=user,
            run_id=m3_env.run_id,
            capability_id="plane.report.submit",
            capability_version="1",
            input_value={"body_markdown": "# 周报\n本周进展"},
        )
    assert second.proposal_id != first.proposal_id
    assert second.contract_revision == 2
    assert m3_env.stub.state.created_requests[-1]["request_id"] != first_request_id

    async with m3_env.factory() as db:
        user = await db.scalar(select(User).where(User.uid == m3_env.uid))
        with pytest.raises(BotError) as stale:
            await bot_collaboration_service.accept_proposal(
                db,
                user=user,
                proposal_id=first.proposal_id,
                request_id="accept-old-contract-1",
                proposal_version=1,
                confirmation_digest=first.confirmation_digest,
                confirmed_rules=["plane.report.submit.confirmation.v1"],
            )
        assert stale.value.code == "bot_collaboration_target_changed"

    async with m3_env.factory() as db:
        user = await db.scalar(select(User).where(User.uid == m3_env.uid))
        accepted = await bot_collaboration_service.accept_proposal(
            db,
            user=user,
            proposal_id=second.proposal_id,
            request_id="accept-new-contract-1",
            proposal_version=1,
            confirmation_digest=second.confirmation_digest,
            confirmed_rules=["plane.report.submit.confirmation.v1"],
        )
        assert accepted["attempt"]["status"] == "QUEUED"


@pytest.mark.parametrize("removed", ["adapter", "rule"])
async def test_outbox_worker_revalidates_adapter_and_rules(m3_env, monkeypatch, removed):
    proposal = await _create_proposal(m3_env)
    async with m3_env.factory() as db:
        user = await db.scalar(select(User).where(User.uid == m3_env.uid))
        await bot_collaboration_service.accept_proposal(
            db,
            user=user,
            proposal_id=PROPOSAL_ID,
            request_id=f"accept-before-{removed}-removed",
            proposal_version=1,
            confirmation_digest=proposal.confirmation_digest,
            confirmed_rules=["plane.report.submit.confirmation.v1"],
        )
    if removed == "adapter":
        monkeypatch.delitem(CAPABILITY_ADAPTERS, ("plane.report.submit", "1"))
    else:
        monkeypatch.delitem(CONFIRMATION_RULE_BINDINGS, "plane.report.submit.confirmation.v1")

    summary = await bot_scheduler.process_outbox_calls(limit=10)

    assert summary == {"processed": 1, "succeeded": 1, "failed": 0}
    assert m3_env.stub.state.execute_calls == 0
    async with m3_env.factory() as db:
        attempt = await db.scalar(select(BotExecutionAttempt))
        stored = await db.scalar(
            select(BotCollaborationProposal).where(BotCollaborationProposal.proposal_id == PROPOSAL_ID)
        )
        assert attempt.status == "FAILED"
        assert stored.status == "INVALID"
        assert stored.failure["code"] in {
            "bot_collaboration_adapter_missing",
            "bot_collaboration_rule_missing",
        }


async def test_archived_instance_blocks_queued_proposal(m3_env):
    proposal = await _create_proposal(m3_env)
    async with m3_env.factory() as db:
        user = await db.scalar(select(User).where(User.uid == m3_env.uid))
        await bot_collaboration_service.accept_proposal(
            db,
            user=user,
            proposal_id=PROPOSAL_ID,
            request_id="accept-before-archive-1",
            proposal_version=1,
            confirmation_digest=proposal.confirmation_digest,
            confirmed_rules=["plane.report.submit.confirmation.v1"],
        )
        instance = await db.get(BotInstance, m3_env.instance_id)
        instance.archived_at = utc_now_naive()
        await db.commit()

    await bot_scheduler.process_outbox_calls(limit=10)

    assert m3_env.stub.state.execute_calls == 0
    async with m3_env.factory() as db:
        attempt = await db.scalar(select(BotExecutionAttempt))
        stored = await db.scalar(
            select(BotCollaborationProposal).where(BotCollaborationProposal.proposal_id == PROPOSAL_ID)
        )
        assert attempt.status == "FAILED"
        assert stored.status == "INVALID"
        assert stored.failure["code"] == "bot_collaboration_instance_not_bound"


async def test_transient_collaboration_preparation_queues_and_recovers(m3_env, monkeypatch, tmp_path):
    grant_calls = _patch_dispatch_runtime(monkeypatch, tmp_path)
    m3_env.stub.state.authorization_mode = "delivery_unavailable_once"

    async with m3_env.factory() as db:
        user = await db.scalar(select(User).where(User.uid == m3_env.uid))
        instance = await db.get(BotInstance, m3_env.instance_id)
        item = await bot_service.dispatch(
            db,
            user=user,
            instance=instance,
            intent="提交本人周报",
            request_id="dispatch-delivery-retry-1",
            collaboration={
                "target": REPORT_TARGET,
                "delivery": REPORT_DELIVERY,
                "declared_capabilities": [{"capability_id": "plane.report.submit", "version": "1"}],
            },
        )
        assert item.status == "PLANNED"
        assert item.run_id is None
        queued = await db.scalar(select(BotOutboxCall).where(BotOutboxCall.id == f"runstart:{item.id}"))
        assert queued is not None and queued.kind == "start_run"
        assert grant_calls == []
        assert (await db.scalar(select(BotOutboxCall).where(BotOutboxCall.id.like("settle:%")))) is None
        queued.next_attempt_at = utc_now_naive() - timedelta(seconds=1)
        await db.commit()

    summary = await bot_scheduler.process_outbox_calls(limit=10)

    assert summary == {"processed": 1, "succeeded": 1, "failed": 0}
    assert grant_calls == ["authorize_run"]
    async with m3_env.factory() as db:
        stored = await db.get(BotItem, str(item.id))
        assert stored.status == "IN_PROGRESS"
        assert stored.run_id is not None
        assert await db.scalar(select(BotOutboxCall).where(BotOutboxCall.id == f"runstart:{item.id}")) is None


async def test_grant_after_collaboration_preparation_is_settled_when_start_fails(
    m3_env, monkeypatch, tmp_path
):
    grant_calls = _patch_dispatch_runtime(monkeypatch, tmp_path)

    async def fail_start(*_args, **_kwargs):
        raise BotError("bot_collaboration_unavailable", "运行启动临时失败")

    monkeypatch.setattr(bot_run_service, "start_bot_run", fail_start)
    async with m3_env.factory() as db:
        user = await db.scalar(select(User).where(User.uid == m3_env.uid))
        instance = await db.get(BotInstance, m3_env.instance_id)
        item = await bot_service.dispatch(
            db,
            user=user,
            instance=instance,
            intent="提交本人周报",
            request_id="dispatch-settle-after-grant-1",
            collaboration={
                "target": REPORT_TARGET,
                "delivery": REPORT_DELIVERY,
                "declared_capabilities": [{"capability_id": "plane.report.submit", "version": "1"}],
            },
        )
        assert item.status == "PLANNED"
        assert item.run_id is None
        assert grant_calls == ["authorize_run"]
        settle = await db.scalar(select(BotOutboxCall).where(BotOutboxCall.id == "settle:grant-m3"))
        runstart = await db.scalar(select(BotOutboxCall).where(BotOutboxCall.id == f"runstart:{item.id}"))
        assert settle is not None and settle.kind == "settle"
        assert settle.payload["run_grant_id"] == "grant-m3"
        assert runstart is not None and runstart.kind == "start_run"


async def test_permission_denied_collaboration_preparation_closes_item(m3_env, monkeypatch, tmp_path):
    grant_calls = _patch_dispatch_runtime(monkeypatch, tmp_path)
    m3_env.stub.state.authorization_mode = "permission_denied"

    async with m3_env.factory() as db:
        user = await db.scalar(select(User).where(User.uid == m3_env.uid))
        instance = await db.get(BotInstance, m3_env.instance_id)
        item = await bot_service.dispatch(
            db,
            user=user,
            instance=instance,
            intent="提交本人周报",
            request_id="dispatch-permission-denied-1",
            collaboration={
                "target": REPORT_TARGET,
                "delivery": REPORT_DELIVERY,
                "declared_capabilities": [{"capability_id": "plane.report.submit", "version": "1"}],
            },
        )
        assert item.status == "CLOSED"
        assert item.closed_reason == "failed"
        assert item.start_error_code == "bot_collaboration_capability_denied"
        assert grant_calls == []
        assert (await db.scalar(select(BotOutboxCall).where(BotOutboxCall.id == f"runstart:{item.id}"))) is None
