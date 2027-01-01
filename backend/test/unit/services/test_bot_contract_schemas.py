"""协议对象必须符合两端共用的契约 Schema。

Schema 由 Plane 仓库拥有（``docs/contracts/agent-integration/schemas``）；测试使用
``test/data/bot-contracts`` 下的快照，并在能读到 Plane 仓库时核对快照没有漂移。
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator, ValidationError
from yuxi.agents.bot_manifest import parse_bot_declaration, publish_declaration
from yuxi.services import bot_service
from yuxi.storage.postgres.models_business import BotAutomation, BotInstance, BotItem
from yuxi.utils.datetime_utils import utc_now_naive

pytestmark = pytest.mark.unit

SCHEMA_DIR = Path(__file__).resolve().parents[2] / "data" / "bot-contracts"
PLANE_SCHEMA_DIR = os.environ.get("PLANE_CONTRACTS_DIR", "")


def _schema(name: str) -> dict:
    return json.loads((SCHEMA_DIR / f"{name}.json").read_text(encoding="utf-8"))


def _validate(name: str, payload: dict) -> None:
    validator = Draft202012Validator(_schema(name), format_checker=Draft202012Validator.FORMAT_CHECKER)
    validator.validate(payload)


def _instance(**changes) -> BotInstance:
    values = {
        "id": "11111111-1111-4111-8111-111111111111",
        "bot_slug": "plane-topic-patrol",
        "manifest_revision": "a" * 64,
        "manifest_snapshot": {"capabilities": {"roles": ["research.topic_patrol"]}},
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
        "binding_error": "",
        "archived_at": None,
        "approval_mode": None,
        "memory_enabled": True,
        "look_around_enabled": False,
        "memory_upkeep_enabled": False,
        "concurrency_limit": 2,
        "daily_unattended_limit": 20,
        "display_name": "课题巡检",
        "display_avatar": {"kind": "builtin", "key": "patrol-owl"},
        "revision": 1,
        "creation_request_id": "req-1",
        "creation_intent_hash": "hash",
        "last_activity_at": None,
        "created_at": utc_now_naive(),
        "updated_at": utc_now_naive(),
    }
    values.update(changes)
    return BotInstance(**values)


def _item(**changes) -> BotItem:
    values = {
        "id": "22222222-2222-4222-8222-222222222222",
        "instance_id": "11111111-1111-4111-8111-111111111111",
        "status": "IN_PROGRESS",
        "source": "DISPATCH",
        "title": "巡检本课题",
        "summary": None,
        "intent": "巡检本课题",
        "requester": {"kind": "user", "uid": "u1", "plane_user_id": None, "label": "u1"},
        "run_id": "run-1",
        "thread_id": "thread-1",
        "run_status": "running",
        "decision": None,
        "answer": None,
        "result": None,
        "evidence_refs": [],
        "dedup_key": None,
        "creation_request_id": "req-item",
        "closed_reason": None,
        "closed_at": None,
        "created_at": utc_now_naive(),
        "updated_at": utc_now_naive(),
    }
    values.update(changes)
    return BotItem(**values)


def test_vendored_schemas_match_plane_repository():
    """快照与 Plane 仓库一致；读不到 Plane 仓库时跳过。"""
    if not PLANE_SCHEMA_DIR or not Path(PLANE_SCHEMA_DIR).is_dir():
        pytest.skip("PLANE_CONTRACTS_DIR 未配置")
    for path in sorted(SCHEMA_DIR.glob("*.json")):
        remote = Path(PLANE_SCHEMA_DIR) / path.name
        assert remote.is_file(), f"Plane 仓库缺少 {path.name}"
        assert json.loads(remote.read_text(encoding="utf-8")) == json.loads(path.read_text(encoding="utf-8"))

    vector = "vectors/bot-collaboration.v1.json"
    remote_vector = Path(PLANE_SCHEMA_DIR).parent / vector
    local_vector = SCHEMA_DIR / vector
    assert remote_vector.is_file(), "Plane 仓库缺少协作契约共享向量"
    assert json.loads(remote_vector.read_text(encoding="utf-8")) == json.loads(local_vector.read_text(encoding="utf-8"))


def test_instance_serialization_matches_contract():
    _validate("bot-instance.v1", bot_service.serialize_instance(_instance()))
    _validate(
        "bot-instance.v1",
        bot_service.serialize_instance(
            _instance(
                visibility="workspace",
                plane_workspace_id="33333333-3333-4333-8333-333333333333",
                plane_workspace_slug="lab",
                plane_ask_scope="users",
                plane_ask_user_ids=["44444444-4444-4444-8444-444444444444"],
                status="INVALID",
                invalid_reason="binding_revoked",
                approval_mode="always_trust",
            )
        ),
    )
    _validate(
        "bot-instance.v1",
        bot_service.serialize_instance(
            _instance(
                status="PAUSED",
                archived_at=utc_now_naive(),
                binding_error="binding_failed",
            )
        ),
    )
    _validate(
        "bot-instance.v1",
        bot_service.serialize_instance(_instance(visibility="team", team_department_ids=[1], team_user_uids=["u2"])),
    )


def test_item_serialization_matches_contract():
    _validate("bot-item.v1", bot_service.serialize_item(_item()))
    _validate(
        "bot-item.v1",
        bot_service.serialize_item(
            _item(
                status="NEEDS_YOU",
                run_status="interrupted",
                decision={
                    "kind": "question",
                    "run_id": "run-1",
                    "created_at": "2026-12-25T00:00:00Z",
                    "expires_at": "2026-12-26T00:00:00Z",
                    "questions": [
                        {
                            "question_id": "q-1",
                            "question": "巡检哪条链？",
                            "options": [{"key": "a", "label": "链 A"}],
                            "multi_select": False,
                            "allow_other": True,
                        }
                    ],
                },
            ),
            viewer_uid="u1",
        ),
    )

    _validate(
        "bot-item.v1",
        bot_service.serialize_item(
            _item(
                status="NEEDS_YOU",
                run_status="interrupted",
                decision={
                    "kind": "approval",
                    "run_id": "run-2",
                    "created_at": "2026-12-25T00:00:00Z",
                    "expires_at": "2026-12-26T00:00:00Z",
                    "tool": {
                        "name": "execute ×2",
                        "args_preview": "[1/2] execute: one\n[2/2] execute: two",
                        "resource": "",
                    },
                    "action_request_count": 2,
                },
            ),
            viewer_uid="u1",
        ),
    )
    _validate(
        "bot-item.v1",
        bot_service.serialize_item(
            _item(
                status="NEEDS_YOU",
                run_status="interrupted",
                decision={
                    "kind": "approval",
                    "run_id": "run-2",
                    "created_at": "2026-12-25T00:00:00Z",
                    "expires_at": "2026-12-26T00:00:00Z",
                    "tool": {"name": "execute", "args_preview": "private"},
                },
            ),
            viewer_uid="u2",
        ),
    )
    _validate(
        "bot-item.v1",
        bot_service.serialize_item(
            _item(
                status="CLOSED",
                closed_reason="completed",
                closed_at=utc_now_naive(),
                summary="巡检完成",
                done_means="输出一份可核对的巡检摘要",
                close_note="已按完成标准核对",
                result={
                    "envelope": {
                        "schema": "plane-agent-result.v1",
                        "task": "research.topic_patrol",
                        "run_id": "bot:item",
                        "summary": "巡检完成",
                        "findings": [],
                    },
                    "landed_refs": [],
                },
                evidence_refs=["stage:1"],
            )
        ),
    )


def test_item_serialization_matches_contract_with_start_failure():
    """起跑失败的事项带 start_failed 与稳定错误码，仍符合 bot-item.v1。"""
    payload = bot_service.serialize_item(
        _item(
            status="CLOSED",
            run_id=None,
            thread_id=None,
            run_status=None,
            closed_reason="failed",
            closed_at=utc_now_naive(),
            start_error_code="chat_model_not_found",
        )
    )
    assert payload["start_failed"] is True
    assert payload["error_code"] == "chat_model_not_found"
    _validate("bot-item.v1", payload)


def test_event_and_automation_serialization_match_contract():
    event = type(
        "Event",
        (),
        {
            "seq": 7,
            "item_id": "22222222-2222-4222-8222-222222222222",
            "instance_id": "11111111-1111-4111-8111-111111111111",
            "type": "item.progress",
            "payload": {"run_id": "run-1", "phase": "tool", "text": "调用工具 plane_list_nodes"},
            "created_at": utc_now_naive(),
        },
    )()
    _validate("bot-item-event.v1", bot_service.serialize_event(event))
    event.type = "memory.reviewed"
    event.payload = {"revision": 2}
    _validate("bot-item-event.v1", bot_service.serialize_event(event))

    automation = BotAutomation(
        id="55555555-5555-4555-8555-555555555555",
        instance_id="11111111-1111-4111-8111-111111111111",
        kind="SCHEDULE",
        schedule={
            "every": "workdays",
            "at": "08:00",
            "times": ["08:00", "12:00", "16:00", "20:00"],
            "timezone": "Asia/Shanghai",
        },
        params={"lookback_days": 7},
        events=[],
        enabled=True,
        next_run_at=utc_now_naive(),
        last_item_id="22222222-2222-4222-8222-222222222222",
        last_status="completed",
        last_run_at=utc_now_naive(),
        revision=1,
        creation_request_id="req",
        created_at=utc_now_naive(),
        updated_at=utc_now_naive(),
    )
    _validate("bot-automation.v1", bot_service.serialize_automation(automation))

    # 进行中的运行与没有事项的跳过不发布 last_run（协议只接受四种终态）。
    automation.last_status = "started"
    assert bot_service.serialize_automation(automation)["last_run"] is None
    automation.last_item_id = None
    automation.last_status = "skipped"
    assert bot_service.serialize_automation(automation)["last_run"] is None


def test_run_serialization_matches_contract():
    run = type(
        "Run",
        (),
        {
            "status": "completed",
            "started_at": utc_now_naive(),
            "finished_at": utc_now_naive(),
            "error_type": None,
            "error_message": None,
            "origin_metadata": {
                "bot": {
                    "plane_workspace_id": "33333333-3333-4333-8333-333333333333",
                    "grant": {
                        "run_grant_id": "66666666-6666-4666-8666-666666666666",
                        "expires_at": "2026-12-25T01:00:00Z",
                    },
                }
            },
        },
    )()
    item = _item(
        status="CLOSED",
        closed_reason="completed",
        result={
            "envelope": {
                "schema": "plane-agent-result.v1",
                "task": "research.topic_patrol",
                "run_id": "bot:item",
                "summary": "完成",
                "findings": [],
            },
            "landed_refs": [],
        },
    )
    _validate("bot-run.v1", bot_service.serialize_run(item, run=run))


def test_run_serialization_prefers_agent_run_over_legacy_item_projection():
    """旧事项 run_status 只作缺 Run 时的兼容读取，存在 AgentRun 时以其状态为准。"""
    run = type(
        "Run",
        (),
        {
            "status": "cancelled",
            "started_at": utc_now_naive(),
            "finished_at": utc_now_naive(),
            "error_type": None,
            "error_message": None,
            "origin_metadata": {},
        },
    )()
    item = _item(
        status="NEEDS_YOU",
        run_id="run-1",
        thread_id="thread-1",
        run_status="interrupted",
    )
    derived = bot_service.serialize_run(item, run=run)
    assert derived["status"] == "cancelled"
    _validate("bot-run.v1", derived)
    legacy = bot_service.serialize_run(item)
    assert legacy["status"] == "interrupted"
    _validate("bot-run.v1", legacy)


def test_published_declaration_and_task_envelope_match_contract():
    declaration = parse_bot_declaration(
        {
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
            "automation_defaults": {"schedule": {"every": "daily", "at": "08:00", "timezone": "Asia/Shanghai"}},
            "unattended_approved": True,
            "template": {"is_template": True, "version": "1.0.0"},
            "memory": {"enabled": True},
        }
    )
    published, state = publish_declaration(declaration, is_preset=True, compliant=True)
    assert state == "approved"
    _validate("synlora-bot-manifest.v2", published)

    envelope = bot_service.build_task_envelope(
        task="research.topic_patrol",
        run_id="bot:22222222-2222-4222-8222-222222222222",
        scope={"workspace_id": "33333333-3333-4333-8333-333333333333", "target_type": "WORKSPACE", "target_id": "x"},
        params={"lookback_days": 7},
        context={"source": "dispatch"},
    )
    _validate("plane-agent-task.v1", envelope)


def test_legacy_plan_import_request_and_result_match_contract():
    """旧计划导入的稳定 ID、幂等键、摘要与逐项结果符合契约。"""
    plan = {
        "schema": "bot-plan-import.v1",
        "plan_id": "70000000-0000-4000-8000-000000000001",
        "idempotency_key": "legacy-plan-70000000-0000-4000-8000-000000000001",
        "plane_workspace_id": "5f0b8a1e-6d0a-4e22-9c9a-2b1d4f0c8e11",
        "workspace_slug": "public-lab",
        "creator_plane_user_id": "d0000000-0000-4000-8000-0000000000aa",
        "bot_slug": "plane-topic-patrol",
        "schedule": {"every": "daily", "at": "08:00", "timezone": "Asia/Shanghai"},
        "params": {"lookback_days": 7},
        "enabled": True,
        "source_digest": "a" * 64,
    }
    _validate("bot-plan-import.v1", plan)
    _validate(
        "bot-plan-import-result.v1",
        {
            "schema": "bot-plan-import-result.v1",
            "plan_id": plan["plan_id"],
            "idempotency_key": plan["idempotency_key"],
            "source_digest": plan["source_digest"],
            "status": "imported",
            "instance_id": "a1c2e3f4-1111-4a2b-8c3d-000000000001",
            "automation_id": "c0000000-0000-4000-8000-000000000001",
            "created": True,
            "restored": False,
        },
    )


def test_result_envelope_allows_findings_with_optional_report():
    """findings 可以伴随可选 report 正文；data 仍与其它分支互斥，未知字段仍被拒绝。"""
    envelope = {
        "schema": "plane-agent-result.v1",
        "task": "research.topic_patrol",
        "run_id": "bot:22222222-2222-4222-8222-222222222222",
        "summary": "巡检 3 条链，发现 1 项材料即将逾期。",
        "findings": [
            {
                "title": "中期报告材料即将逾期",
                "evidence_refs": ["stage:2f3a9c7e"],
                "confidence": 0.82,
                "category": "overdue_submission",
            }
        ],
        "report": {"markdown": "## 巡检结论\n\n| 链 | 状态 |\n| --- | --- |\n| 链 A | 正常 |"},
    }
    _validate("plane-agent-result.v1", envelope)

    with pytest.raises(ValidationError):
        _validate("plane-agent-result.v1", {**envelope, "data": {"k": 1}})
    with pytest.raises(ValidationError):
        _validate("plane-agent-result.v1", {**envelope, "reply": "x"})
    with pytest.raises(ValidationError):
        _validate("plane-agent-result.v1", {**envelope, "report": {"markdown": "x", "html": "y"}})
