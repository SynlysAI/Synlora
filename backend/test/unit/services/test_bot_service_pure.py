"""Bot 用例层的纯函数：周期、参数、过滤、序列化与任务信封。"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
import httpx
from yuxi.services import bot_automation_service
from yuxi.services import bot_run_service, bot_service
from yuxi.services.bot_collaboration_contract import DeliveryRef, ScopeResolution, TaskBrief
from yuxi.services import plane_bot_client
from yuxi.services.bot_errors import BotError
from yuxi.storage.postgres.models_business import BotAutomation, BotInstance, BotItem
from yuxi.utils.datetime_utils import utc_now_naive

pytestmark = pytest.mark.unit


def _instance(**changes) -> BotInstance:
    values = {
        "id": "11111111-1111-1111-1111-111111111111",
        "bot_slug": "plane-topic-patrol",
        "manifest_revision": "rev",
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
        "id": "22222222-2222-2222-2222-222222222222",
        "instance_id": "11111111-1111-1111-1111-111111111111",
        "status": "PLANNED",
        "source": "DISPATCH",
        "title": "巡检本课题",
        "summary": None,
        "intent": "巡检本课题",
        "done_means": None,
        "close_note": None,
        "requester": {"kind": "user", "uid": "u1", "plane_user_id": None, "label": "u1"},
        "run_id": None,
        "thread_id": None,
        "run_status": None,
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


def test_gfz_patrol_requires_plane_binding_for_schedule():
    """GFZ 行政巡检缺少 Plane 工作区时不能启用定时自动化。"""
    instance = _instance(
        bot_slug="plane-gfz-patrol",
        manifest_snapshot={"capabilities": {"roles": ["administrative.gfz_patrol"]}},
    )
    with pytest.raises(BotError) as failure:
        bot_service._require_automation_plane_binding(instance, "SCHEDULE")
    assert failure.value.code == "bot_plane_binding_required"


def test_validate_schedule_normalizes_and_rejects():
    assert bot_service.validate_schedule({"every": "weekly", "at": "09:00", "weekdays": [3, 1], "timezone": "UTC"}) == {
        "every": "weekly",
        "at": "09:00",
        "timezone": "UTC",
        "weekdays": [1, 3],
    }
    for invalid in (
        {"every": "monthly"},
        {"every": "daily", "at": "24:00"},
        {"every": "daily", "at": "9:00"},
        {"every": "weekly"},
        {"every": "daily", "weekdays": [1]},
        {"every": "daily", "timezone": "localtime"},
        {"every": "daily", "unknown": 1},
        "not-an-object",
    ):
        with pytest.raises(BotError) as excinfo:
            bot_service.validate_schedule(invalid)
        assert excinfo.value.code == "bot_automation_invalid"


def test_validate_schedule_supports_multiple_times_and_next_slot():
    schedule = bot_service.validate_schedule(
        {
            "every": "workdays",
            "at": "08:00",
            "times": ["20:00", "12:00", "08:00", "16:00"],
            "timezone": "Asia/Shanghai",
        }
    )
    assert schedule["times"] == ["08:00", "12:00", "16:00", "20:00"]

    # 周五 16:30（上海）= 08:30 UTC，下一次是当天 20:00（12:00 UTC）。
    friday = bot_service.next_run_at(schedule, after=datetime(2026, 12, 25, 8, 30))
    assert friday == datetime(2026, 12, 25, 12, 0)
    # 周五 20:30 后跨周末，下一次为周一 08:00。
    after_friday = bot_service.next_run_at(schedule, after=datetime(2026, 12, 25, 13, 0))
    assert after_friday == datetime(2026, 12, 28, 0, 0)

    for invalid in (
        {"every": "workdays", "at": "08:00", "times": ["09:00"]},
        {"every": "workdays", "at": "08:00", "times": ["08:00", "08:00"]},
        {"every": "workdays", "at": "08:00", "times": ["24:00"]},
    ):
        with pytest.raises(BotError) as excinfo:
            bot_service.validate_schedule(invalid)
        assert excinfo.value.code == "bot_automation_invalid"


def test_event_filters_validate_uuid_and_match_numeric_severity():
    chain_id = "11111111-1111-1111-1111-111111111111"
    normalized = bot_service._validate_events(
        [
            {
                "event_key": "reagent.alert_created",
                "filters": {"chain_ids": [chain_id], "severity": [2], "statuses": ["OPEN"]},
            }
        ]
    )
    assert normalized[0]["filters"] == {
        "chain_ids": [chain_id],
        "statuses": ["OPEN"],
        "severity": ["2"],
    }
    float_normalized = bot_service._validate_events(
        [{"event_key": "reagent.alert_created", "filters": {"severity": [2.0]}}]
    )
    assert float_normalized[0]["filters"] == {"severity": ["2"]}
    assert bot_service._filter_matches({"severity": ["2"]}, {"severity": 2}) is True
    with pytest.raises(BotError) as excinfo:
        bot_service._validate_events(
            [{"event_key": "research_chain.task_updated", "filters": {"chain_ids": ["not-a-uuid"]}}]
        )
    assert excinfo.value.code == "bot_automation_invalid"


@pytest.mark.asyncio
async def test_list_team_options_returns_only_display_fields(monkeypatch):
    class FakeDepartmentRepository:
        def __init__(self, db):
            assert db == "db"

        async def list_name_options(self, *, limit):
            assert limit == 200
            return [(2, "生命科学学院"), (3, "化学学院")]

    class FakeUserRepository:
        def __init__(self, db):
            assert db == "db"

        async def list_member_options(self, *, limit):
            assert limit == 500
            return [("u1", "成员一", 2), ("u2", "成员二", None)]

    monkeypatch.setattr(bot_service, "DepartmentRepository", FakeDepartmentRepository)
    monkeypatch.setattr(bot_service, "UserRepository", FakeUserRepository)

    assert await bot_service.list_team_options("db") == {
        "departments": [
            {"id": 2, "name": "生命科学学院"},
            {"id": 3, "name": "化学学院"},
        ],
        "users": [
            {"uid": "u1", "name": "成员一", "department_id": 2},
            {"uid": "u2", "name": "成员二", "department_id": None},
        ],
    }


def test_next_run_at_for_each_cadence():
    after = datetime(2026, 12, 25, 1, 30)  # UTC 周五 01:30

    hourly = bot_service.next_run_at({"every": "hourly", "at": "08:15", "timezone": "UTC"}, after=after)
    assert hourly == datetime(2026, 12, 25, 2, 15)

    daily = bot_service.next_run_at({"every": "daily", "at": "08:00", "timezone": "UTC"}, after=after)
    assert daily == datetime(2026, 12, 25, 8, 0)

    workdays = bot_service.next_run_at({"every": "workdays", "at": "08:00", "timezone": "UTC"}, after=after)
    assert workdays == datetime(2026, 12, 25, 8, 0)  # 周五
    weekend = bot_service.next_run_at(
        {"every": "workdays", "at": "08:00", "timezone": "UTC"}, after=datetime(2026, 12, 26, 9, 0)
    )
    assert weekend == datetime(2026, 12, 28, 8, 0)  # 跳过周末到周一

    weekly = bot_service.next_run_at(
        {"every": "weekly", "at": "08:00", "timezone": "UTC", "weekdays": [1]}, after=after
    )
    assert weekly == datetime(2026, 12, 28, 8, 0)


def test_next_run_at_respects_timezone():
    # 上海 08:00 = UTC 00:00
    result = bot_service.next_run_at(
        {"every": "daily", "at": "08:00", "timezone": "Asia/Shanghai"}, after=datetime(2026, 12, 25, 1, 0)
    )
    assert result == datetime(2026, 12, 26, 0, 0)


def test_validate_params_against_schema():
    schema = {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "lookback_days": {"type": "integer", "minimum": 1, "maximum": 30, "default": 7},
            "mode": {"enum": ["fast", "full"]},
        },
        "required": ["lookback_days"],
    }

    assert bot_service.validate_params(schema, {"lookback_days": 3, "mode": "fast"}) == {
        "lookback_days": 3,
        "mode": "fast",
    }
    assert bot_service.validate_params(schema, {}) == {"lookback_days": 7}
    assert bot_service.validate_params(schema, {"lookback_days": 99}) == {"lookback_days": 30}
    assert bot_service.validate_params(None, {}) == {}
    for invalid in (
        {"lookback_days": "3"},
        {"lookback_days": True},
        {"unknown": 1},
        ["lookback_days"],
    ):
        with pytest.raises(BotError) as excinfo:
            bot_service.validate_params(schema, invalid)
        assert excinfo.value.code == "bot_automation_invalid"
    with pytest.raises(BotError):
        bot_service.validate_params(None, {"anything": 1})

    bounded = {
        "type": "object",
        "properties": {
            "period": {"type": "string", "minLength": 1, "maxLength": 8},
        },
    }
    with pytest.raises(BotError) as short:
        bot_service.validate_params(bounded, {"period": ""})
    assert short.value.code == "bot_automation_invalid"
    with pytest.raises(BotError) as long:
        bot_service.validate_params(bounded, {"period": "123456789"})
    assert long.value.code == "bot_automation_invalid"


def test_automation_requires_contract_includes_scope_target_and_native_delivery():
    """原生 Thread 交付只在确实没有 Plane 范围、目标或能力时跳过契约。"""
    native = TaskBrief(
        intent="生成摘要",
        scope=ScopeResolution(provider="synlora"),
        delivery=DeliveryRef(
            provider="synlora",
            kind="THREAD_ARTIFACT",
            object_id="thread-1",
            version="1",
        ),
    ).model_dump(mode="json", by_alias=True)
    automation = SimpleNamespace(task_brief=native, declared_capabilities=[])
    assert bot_automation_service.automation_requires_contract(automation) is False

    scoped = TaskBrief(
        intent="生成摘要",
        scope=ScopeResolution(provider="plane", relation_modes=("responsible",)),
        delivery=DeliveryRef(
            provider="synlora",
            kind="THREAD_ARTIFACT",
            object_id="thread-1",
            version="1",
        ),
    ).model_dump(mode="json", by_alias=True)
    assert (
        bot_automation_service.automation_requires_contract(
            SimpleNamespace(task_brief=scoped, declared_capabilities=[])
        )
        is True
    )


def test_unattended_intent_keeps_look_around_read_only_constraint():
    """存量四处看看即使带有任务简报，也不能丢掉只读安全约束。"""
    intent = bot_service._unattended_run_intent(
        "LOOK_AROUND",
        {"intent": "生成摘要"},
    )
    assert intent is not None
    assert "只读检查授权范围内的数据" in intent
    assert "不要执行修改" in intent
    assert "任务简报：生成摘要" in intent
    assert bot_service._unattended_run_intent("SCHEDULE", {"intent": "生成摘要"}) == "生成摘要"


def test_event_filter_matching_and_merge():
    payload = {"chain_id": "c1", "project_id": "p1", "status": "Done", "severity": 2}
    chain_id = "11111111-2222-3333-4444-555555555555"

    assert bot_service._filter_matches({}, payload) is True
    assert bot_service._filter_matches({"chain_ids": ["c1"]}, payload) is True
    assert bot_service._filter_matches({"chain_ids": ["c2"]}, payload) is False
    assert bot_service._filter_matches({"statuses": ["Done"]}, payload) is True
    assert bot_service._filter_matches(
        {"statuses": ["In Progress"]}, {"status": "started", "state_name": "In Progress"}
    )
    assert bot_service._filter_matches({"severity": [3]}, payload) is False
    assert bot_service._filter_matches({"chain_ids": ["c1"]}, {}) is False
    assert bot_service._filter_matches({"chain_ids": [chain_id]}, {"chain_id": chain_id.upper()}) is True
    assert bot_service._filter_matches({"severity": ["2"]}, {"severity": 2.0}) is True

    merged = bot_service.merge_filters(
        [
            {"filters": {"chain_ids": ["c1"]}},
            {"filters": {"chain_ids": ["c2"], "statuses": ["Done"]}},
        ]
    )
    # 第一个自动化不按状态过滤：并集在状态维度上不限。
    assert merged == {"chain_ids": ["c1", "c2"]}
    assert bot_service.merge_filters(
        [
            {"filters": {"chain_ids": ["c1"], "statuses": ["Done"]}},
            {"filters": {"chain_ids": ["c2"], "statuses": ["Blocked"]}},
        ]
    ) == {"chain_ids": ["c1", "c2"], "statuses": ["Blocked", "Done"]}


def test_look_around_dedup_key_ignores_confidence_and_finding_order():
    first = {
        "findings": [
            {
                "title": "阶段材料缺失",
                "description": "缺少伦理批件",
                "evidence_refs": ["stage:2", "stage:1"],
                "confidence": 0.9,
            },
            {
                "title": "任务负责人不在阶段成员内",
                "evidence_refs": ["task:3"],
                "confidence": 0.6,
            },
        ]
    }
    second = {
        "findings": [
            {
                "title": "任务负责人不在阶段成员内",
                "evidence_refs": ["task:3"],
                "confidence": 0.4,
            },
            {
                "title": "阶段材料缺失",
                "description": "缺少伦理批件",
                "evidence_refs": ["stage:1", "stage:2"],
                "confidence": 0.7,
            },
        ]
    }

    assert bot_service._look_around_dedup_key(first, "摘要") == bot_service._look_around_dedup_key(second, "不同摘要")
    changed = {
        "findings": [
            {
                "title": "阶段材料缺失",
                "description": "缺少伦理批件",
                "evidence_refs": ["stage:2"],
                "confidence": 0.9,
            }
        ]
    }
    assert bot_service._look_around_dedup_key(first, "摘要") != bot_service._look_around_dedup_key(changed, "摘要")


def test_next_run_at_fold_zero_prevents_duplicate_dst_fire():
    schedule = {"every": "daily", "at": "01:30", "timezone": "America/New_York"}
    # 2026-11-01 01:30 在纽约出现两次；fold=0 只取第一次（EDT，05:30 UTC）。
    assert bot_service.next_run_at(schedule, after=datetime(2026, 10, 31, 23, 0)) == datetime(2026, 11, 1, 5, 30)
    # 第一次已过去后，下一次取次日（EST，06:30 UTC），不重复触发同一时点。
    assert bot_service.next_run_at(schedule, after=datetime(2026, 11, 1, 5, 45)) == datetime(2026, 11, 2, 6, 30)


@pytest.mark.asyncio
async def test_match_event_automations_returns_deterministic_lock_order(monkeypatch):
    """事件匹配结果按 owner 与实例排序，避免并发触发以相反顺序获取事务锁。"""
    instance_b = SimpleNamespace(id="22222222-2222-2222-2222-222222222222", owner_uid="user-b", status="ACTIVE")
    instance_a = SimpleNamespace(id="11111111-1111-1111-1111-111111111111", owner_uid="user-a", status="ACTIVE")
    automation_b = SimpleNamespace(
        id="automation-b",
        instance_id=instance_b.id,
        events=[{"event_key": "work_item.status_changed", "filters": {}}],
    )
    automation_a = SimpleNamespace(
        id="automation-a",
        instance_id=instance_a.id,
        events=[{"event_key": "work_item.status_changed", "filters": {}}],
    )

    class FakeRepository:
        def __init__(self, db):
            self.db = db

        async def list_instances_for_workspace(self, workspace_id):
            return [instance_b, instance_a]

        async def list_event_automations(self, instance_ids):
            return [automation_b, automation_a]

    monkeypatch.setattr(bot_service, "BotRepository", FakeRepository)
    matched = await bot_service.match_event_automations(
        None,
        workspace_id=str(uuid.uuid4()),
        event_key="work_item.status_changed",
        payload={"status": "Done"},
    )
    assert [str(instance.id) for instance, _automation in matched] == [instance_a.id, instance_b.id]
    # 任一自动化不限即不限
    assert bot_service.merge_filters([{"filters": {}}, {"filters": {"chain_ids": ["c1"]}}]) == {}


def test_serialize_instance_matches_contract_shape():
    payload = bot_service.serialize_instance(
        _instance(),
        counts={"needs_you": 1, "in_progress": 0, "suggested": 0, "planned": 2},
        can_manage=False,
    )

    assert payload["instance_id"] == "11111111-1111-1111-1111-111111111111"
    assert payload["bot_slug"] == "plane-topic-patrol"
    assert payload["visibility"] == "personal"
    assert payload["status"] == "ACTIVE"
    assert payload["counts"]["needs_you"] == 1
    assert payload["display"]["avatar"]["key"] == "patrol-owl"
    assert payload["can_manage"] is False
    assert "invalid_reason" not in payload
    assert "plane_workspace" not in payload

    invalid = bot_service.serialize_instance(_instance(status="INVALID", invalid_reason="binding_revoked"))
    assert invalid["invalid_reason"] == "binding_revoked"

    archived = bot_service.serialize_instance(
        _instance(
            status="PAUSED",
            archived_at=utc_now_naive(),
            binding_error="binding_failed",
        )
    )
    assert archived["archived_at"].endswith("Z")
    assert archived["binding_error"] == "binding_failed"

    workspace = bot_service.serialize_instance(
        _instance(visibility="workspace", plane_workspace_id="w1", plane_ask_scope="users", plane_ask_user_ids=["u2"])
    )
    assert workspace["plane_workspace"] == {
        "workspace_id": "w1",
        "workspace_slug": "",
        "ask_scope": "users",
        "ask_user_ids": ["u2"],
    }


def test_serialize_item_hides_decision_unless_needs_you():
    decision = {"kind": "question", "questions": []}
    waiting = bot_service.serialize_item(_item(status="NEEDS_YOU", decision=decision), viewer_uid="u1")
    assert waiting["decision"] == {**decision, "can_answer": True}
    assert "closed_at" not in waiting

    hidden = bot_service.serialize_item(_item(status="NEEDS_YOU", decision=decision), viewer_uid="u2")
    assert hidden["decision"]["can_answer"] is False
    assert hidden["decision"]["blocked_reason"] == "not_requester"
    assert "questions" not in hidden["decision"]

    answered = bot_service.serialize_item(_item(status="IN_PROGRESS", decision=decision))
    assert answered["decision"] is None

    closed = bot_service.serialize_item(_item(status="CLOSED", closed_reason="completed", closed_at=utc_now_naive()))
    assert closed["closed_reason"] == "completed"
    assert closed["closed_at"] is not None


def test_serialize_instance_reports_effective_approval_policy():
    normal = bot_service.serialize_instance(_instance(approval_mode="always_trust"))
    assert normal["effective_approval_mode"] == "always_trust"
    assert normal["approval_mode_source"] == "instance"
    assert normal["approval_mode_locked"] is False

    weekly = bot_service.serialize_instance(
        _instance(
            approval_mode="always_trust",
            manifest_snapshot={
                "capabilities": {"roles": ["research.weekly_report"]},
                "approval": "default",
            },
        )
    )
    assert weekly["effective_approval_mode"] == "always_trust"
    assert weekly["approval_mode_source"] == "instance"
    assert weekly["approval_mode_locked"] is False
    assert "approval_mode_lock_reason" not in weekly

    legacy = bot_service.serialize_instance(
        _instance(
            approval_mode="default",
            manifest_snapshot={"capabilities": {"roles": ["research.weekly_report"]}},
        )
    )
    assert legacy["effective_approval_mode"] == "default"
    assert legacy["approval_mode_source"] == "instance"


def test_serialize_event_keeps_trusted_mirror_and_redacts_user_view():
    event = SimpleNamespace(
        seq=7,
        item_id="item-1",
        instance_id="instance-1",
        type="item.needs_you",
        payload={
            "decision": {
                "kind": "question",
                "run_id": "run-1",
                "required_actor_uid": "u1",
                "created_at": "2026-12-29T00:00:00Z",
                "expires_at": "2026-12-30T00:00:00Z",
                "questions": [{"question_id": "q1", "question": "私有问题"}],
            },
            "evidence_refs": [],
        },
        created_at=utc_now_naive(),
    )

    trusted = bot_service.serialize_event(event, can_view_decision=True)
    assert "required_actor_uid" not in trusted["payload"]["decision"]
    assert trusted["payload"]["decision"]["questions"][0]["question"] == "私有问题"

    hidden = bot_service.serialize_event(event)
    assert hidden["payload"]["decision"]["can_answer"] is False
    assert hidden["payload"]["decision"]["blocked_reason"] == "not_requester"
    assert "questions" not in hidden["payload"]["decision"]


def test_serialize_item_includes_done_means_and_close_note():
    item = _item(
        status="CLOSED",
        closed_reason="cancelled",
        closed_at=utc_now_naive(),
        done_means="输出一份可核对的巡检摘要",
        close_note="本周无新增事件，人工取消",
    )

    payload = bot_service.serialize_item(item)

    assert payload["done_means"] == "输出一份可核对的巡检摘要"
    assert payload["close_note"] == "本周无新增事件，人工取消"


def test_serialize_automation_reports_last_run():
    automation = BotAutomation(
        id="a1",
        instance_id="i1",
        kind="SCHEDULE",
        schedule={"every": "daily", "at": "08:00", "timezone": "UTC"},
        params={},
        events=[],
        enabled=True,
        next_run_at=utc_now_naive(),
        last_item_id="22222222-2222-4222-8222-222222222222",
        last_status="completed",
        last_run_at=utc_now_naive(),
        revision=2,
        creation_request_id="req",
        created_at=utc_now_naive(),
        updated_at=utc_now_naive(),
    )
    payload = bot_service.serialize_automation(automation)

    assert payload["automation_id"] == "a1"
    assert payload["last_run"]["status"] == "completed"
    assert payload["revision"] == 2
    assert "events" not in payload

    # 进行中的运行不发布 last_run（协议只接受四种终态）。
    automation.last_status = "started"
    assert bot_service.serialize_automation(automation)["last_run"] is None


def test_task_envelope_and_prompt():
    envelope = bot_service.build_task_envelope(
        task="research.topic_patrol",
        run_id="bot:item",
        scope={"workspace_id": "w1", "target_type": "WORKSPACE", "target_id": "w1"},
        params={"lookback_days": 7},
        context={"source": "dispatch"},
    )
    assert envelope["schema"] == "plane-agent-task.v1"
    assert envelope["task"] == "research.topic_patrol"

    prompt = bot_service.render_run_prompt(envelope, intent="巡检本课题")
    assert prompt.startswith("{")
    assert prompt.endswith("用户意图（本次运行）：\n巡检本课题")
    assert bot_service.render_run_prompt(envelope).count("用户意图") == 0


def test_task_key_uses_query_role_only_for_dispatch():
    """声明 administrative.query 的巡检实例把人工派发当查询任务，自动化仍用主角色。"""
    instance = _instance(
        bot_slug="plane-gfz-patrol",
        manifest_snapshot={"capabilities": {"roles": ["administrative.gfz_patrol", "administrative.query"]}},
    )

    assert bot_service._task_key(instance, kind="dispatch") == "administrative.query"
    for kind in ("automation", "event", "look_around"):
        assert bot_service._task_key(instance, kind=kind) == "administrative.gfz_patrol"
    assert bot_service._task_key(instance) == "administrative.gfz_patrol"
    # 没有声明查询角色的 Bot 仍沿用主角色。
    assert bot_service._task_key(_instance(), kind="dispatch") == "research.topic_patrol"
    # 存量实例的旧快照只有主角色；升级定义修订写入新快照后才切到查询角色。
    legacy = _instance(
        bot_slug="plane-gfz-patrol",
        manifest_snapshot={"capabilities": {"roles": ["administrative.gfz_patrol"]}},
    )
    assert bot_service._task_key(legacy, kind="dispatch") == "administrative.gfz_patrol"
    legacy.manifest_snapshot = {"capabilities": {"roles": ["administrative.gfz_patrol", "administrative.query"]}}
    assert bot_service._task_key(legacy, kind="dispatch") == "administrative.query"


@pytest.mark.asyncio
async def test_dispatch_params_inherits_schedule_automation(monkeypatch):
    """派发缺省参数继承实例自动化参数；显式键优先，缺省键才查自动化并回落 schema 默认值。"""
    schema = {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "project_query": {"type": "string", "default": "GFZ"},
            "max_tasks_per_project": {"type": "integer", "minimum": 1, "maximum": 50, "default": 30},
        },
    }
    instance = _instance(
        manifest_snapshot={
            "capabilities": {"roles": ["administrative.gfz_patrol"]},
            "automation_defaults": {"params_schema": schema},
        }
    )

    class _Repo:
        def __init__(self, rows):
            self.rows = rows
            self.calls = 0

        async def list_business_automations(self, instance_id):
            self.calls += 1
            return [row for row in self.rows if row.kind != "MEMORY_UPKEEP"]

    enabled_schedule = SimpleNamespace(
        kind="SCHEDULE",
        enabled=True,
        params={"project_query": "GFZ项目经费支出", "max_tasks_per_project": 50},
    )
    disabled_schedule = SimpleNamespace(
        kind="SCHEDULE",
        enabled=False,
        params={"project_query": "旧项目", "max_tasks_per_project": 10},
    )
    look_around = SimpleNamespace(kind="LOOK_AROUND", enabled=True, params={"project_query": "四处看看"})
    upkeep = SimpleNamespace(kind="MEMORY_UPKEEP", enabled=True, params={"project_query": "记忆维护"})
    repo = _Repo([look_around, upkeep, disabled_schedule, enabled_schedule])
    monkeypatch.setattr(bot_service, "BotRepository", lambda db: repo)

    assert await bot_service._dispatch_params(None, instance=instance, params=None) == {
        "project_query": "GFZ项目经费支出",
        "max_tasks_per_project": 50,
    }
    assert await bot_service._dispatch_params(None, instance=instance, params={"project_query": "另一个项目"}) == {
        "project_query": "另一个项目",
        "max_tasks_per_project": 50,
    }
    # 显式参数覆盖全部 schema 键时不再读取自动化。
    assert await bot_service._dispatch_params(
        None, instance=instance, params={"project_query": "另一个项目", "max_tasks_per_project": 5}
    ) == {"project_query": "另一个项目", "max_tasks_per_project": 5}
    assert repo.calls == 2

    # 没有启用的 SCHEDULE 时退到任一 SCHEDULE，再退到任一启用的业务自动化，最后才是 schema 默认值；
    # 记忆维护计划不参与派发参数继承。
    monkeypatch.setattr(bot_service, "BotRepository", lambda db: _Repo([look_around, upkeep, disabled_schedule]))
    assert await bot_service._dispatch_params(None, instance=instance, params=None) == {
        "project_query": "旧项目",
        "max_tasks_per_project": 10,
    }
    monkeypatch.setattr(bot_service, "BotRepository", lambda db: _Repo([look_around, upkeep]))
    assert await bot_service._dispatch_params(None, instance=instance, params=None) == {
        "project_query": "四处看看",
        "max_tasks_per_project": 30,
    }
    monkeypatch.setattr(bot_service, "BotRepository", lambda db: _Repo([]))
    assert await bot_service._dispatch_params(None, instance=instance, params=None) == {
        "project_query": "GFZ",
        "max_tasks_per_project": 30,
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("bad_params", [["lookback_days"], "lookback_days", 1])
async def test_dispatch_params_rejects_non_object(bad_params):
    """params 不是对象时按参数错误拒绝，不能抛 ValueError 或当成空对象。"""
    instance = _instance(
        manifest_snapshot={
            "capabilities": {"roles": ["administrative.gfz_patrol"]},
            "automation_defaults": {
                "params_schema": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {"lookback_days": {"type": "integer", "default": 7}},
                }
            },
        }
    )

    with pytest.raises(BotError) as failure:
        await bot_service._dispatch_params(None, instance=instance, params=bad_params)
    assert failure.value.code == "bot_automation_invalid"


def test_merge_task_context_prefers_local_source_fields():
    envelope = bot_service.build_task_envelope(
        task="research.topic_patrol",
        run_id="bot:item",
        scope={"workspace_id": "w1", "target_type": "WORKSPACE", "target_id": "w1"},
        params={"lookback_days": 3},
        context={"source": "dispatch"},
    )
    grant = {
        "context": {
            "changed_chains": [{"ref": {"id": "chain-1"}, "event_count": 2}],
            "target_chain": {"ref": {"id": "chain-2"}},
            "scope_source": "plane",
        }
    }

    merged = bot_service.merge_task_context(envelope, grant)

    assert merged is not envelope
    assert merged["context"]["source"] == "dispatch"
    assert merged["context"]["changed_chains"] == grant["context"]["changed_chains"]
    assert merged["context"]["target_chain"] == grant["context"]["target_chain"]
    assert merged["context"]["scope_source"] == "plane"
    assert "changed_chains" not in envelope["context"]


@pytest.mark.asyncio
async def test_start_run_merges_plane_context_and_passes_params(monkeypatch):
    """授权返回的范围进入实际运行 prompt；授权请求携带清单参数。"""
    captured: dict = {}

    async def fake_authorize_run(*args, **kwargs):
        captured["params"] = kwargs.get("params")
        return {
            "run_grant_id": "grant-1",
            "context": {
                "changed_chains": [{"ref": {"id": "chain-1"}}],
                "scope_source": "plane",
            },
        }

    class FakeRunService:
        async def start_bot_run(self, db, **kwargs):
            captured["prompt"] = kwargs["prompt"]
            return SimpleNamespace(id="run-1", conversation_thread_id="thread-1"), False

    async def fake_mark_item_in_progress(*args, **kwargs):
        captured["marked"] = True

    class FakeDB:
        async def scalar(self, stmt):
            return SimpleNamespace(uid="u1")

        async def commit(self):
            captured["committed"] = True

    monkeypatch.setattr(bot_service.plane_bot_client, "authorize_run", fake_authorize_run)
    monkeypatch.setattr(bot_service, "_bot_run_service", lambda: FakeRunService())
    monkeypatch.setattr(bot_service, "mark_item_in_progress", fake_mark_item_in_progress)
    envelope = bot_service.build_task_envelope(
        task="research.topic_patrol",
        run_id="bot:item",
        scope={"workspace_id": "w1", "target_type": "WORKSPACE", "target_id": "w1"},
        params={"lookback_days": 7},
        context={"source": "dispatch"},
    )

    await bot_service._start_run_for_item(
        FakeDB(),
        instance=_instance(plane_workspace_id="w1"),
        item=_item(),
        agent=SimpleNamespace(),
        run_uid="u1",
        kind="dispatch",
        request_id="req-start",
        envelope=envelope,
        intent="巡检本课题",
    )

    assert captured["params"] == {"lookback_days": 7}
    assert captured["prompt"].find('"changed_chains"') >= 0
    assert captured["prompt"].endswith("用户意图（本次运行）：\n巡检本课题")
    assert captured["marked"] is True and captured["committed"] is True


@pytest.mark.asyncio
async def test_start_run_queues_on_retryable_authorize_failure(monkeypatch):
    """并发授权超限保留排队事项并提交可恢复启动，不关闭任务。"""
    captured: dict = {}

    async def busy_authorize_run(*args, **kwargs):
        raise BotError("bot_grant_in_flight", "该实例的并发授权已达上限，请稍后再试")

    async def fake_queue(*args, **kwargs):
        captured["queued"] = True

    class FakeDB:
        async def scalar(self, stmt):
            return SimpleNamespace(uid="u1")

        async def commit(self):
            captured["committed"] = True

    monkeypatch.setattr(bot_service.plane_bot_client, "authorize_run", busy_authorize_run)
    monkeypatch.setattr(bot_service, "_queue_run_start", fake_queue)
    envelope = bot_service.build_task_envelope(
        task="research.topic_patrol",
        run_id="bot:item",
        scope={"workspace_id": "w1", "target_type": "WORKSPACE", "target_id": "w1"},
        params={},
        context={"source": "dispatch"},
    )

    started = await bot_service._start_run_for_item(
        FakeDB(),
        instance=_instance(plane_workspace_id="w1"),
        item=_item(),
        agent=SimpleNamespace(),
        run_uid="u1",
        kind="dispatch",
        request_id="req-retryable",
        envelope=envelope,
        intent="巡检本课题",
    )

    assert started is False
    assert captured == {"committed": True, "queued": True}


@pytest.mark.asyncio
async def test_start_run_closes_item_on_terminal_authorize_failure(monkeypatch):
    """终态授权失败仍把事项收敛为 failed 并提交，不回滚。"""
    captured: dict = {}

    async def denied_authorize_run(*args, **kwargs):
        raise BotError("plane_authorize_denied", "Plane 拒绝了本次运行授权", details={"reason": "not_member"})

    async def fake_close(*args, **kwargs):
        captured["closed"] = True

    class FakeDB:
        async def scalar(self, stmt):
            return SimpleNamespace(uid="u1")

        async def commit(self):
            captured["committed"] = True

        async def rollback(self):
            captured["rolled_back"] = True

    monkeypatch.setattr(bot_service.plane_bot_client, "authorize_run", denied_authorize_run)
    monkeypatch.setattr(bot_service, "_close", fake_close)
    envelope = bot_service.build_task_envelope(
        task="research.topic_patrol",
        run_id="bot:item",
        scope={"workspace_id": "w1", "target_type": "WORKSPACE", "target_id": "w1"},
        params={},
        context={"source": "dispatch"},
    )

    with pytest.raises(BotError) as failure:
        await bot_service._start_run_for_item(
            FakeDB(),
            instance=_instance(plane_workspace_id="w1"),
            item=_item(),
            agent=SimpleNamespace(),
            run_uid="u1",
            kind="dispatch",
            request_id="req-terminal",
            envelope=envelope,
            intent="巡检本课题",
        )

    assert failure.value.code == "plane_authorize_denied"
    assert captured == {"closed": True, "committed": True}


@pytest.mark.asyncio
async def test_plane_authorize_forwards_manifest_params_and_returns_context(monkeypatch):
    captured = {}

    async def fake_resolve_user(*args, **kwargs):
        return "plane-user-1"

    async def fake_post(*, url, plane_user_id, payload, method="POST"):
        captured.update(url=url, plane_user_id=plane_user_id, payload=payload)
        return httpx.Response(
            200,
            json={
                "run_grant_id": "grant-1",
                "context": {"changed_chains": [{"ref": {"id": "chain-1"}}]},
            },
        )

    monkeypatch.setattr(plane_bot_client, "resolve_plane_user_id", fake_resolve_user)
    monkeypatch.setattr(plane_bot_client, "_base_url", lambda workspace_id: "http://plane.test")
    monkeypatch.setattr(plane_bot_client, "_post", fake_post)
    grant = await plane_bot_client.authorize_run(
        object(),
        user=SimpleNamespace(uid="u1"),
        workspace_id="workspace-1",
        instance_id="instance-1",
        bot_slug="plane-topic-patrol",
        kind="dispatch",
        request_id="request-1",
        params={"lookback_days": 7},
    )

    assert captured["payload"]["params"] == {"lookback_days": 7}
    assert grant["context"]["changed_chains"][0]["ref"]["id"] == "chain-1"


@pytest.mark.asyncio
async def test_plane_authorize_run_maps_409_by_plane_code(monkeypatch):
    """409 按 Plane 的 code 分派：并发超限可重试、请求冲突显式冲突、未知 409 仍是本地并发语义。"""
    monkeypatch.setattr(plane_bot_client, "resolve_plane_user_id", lambda *args, **kwargs: _async_value("plane-user-1"))
    monkeypatch.setattr(plane_bot_client, "_base_url", lambda workspace_id: "http://plane.test")

    async def authorize_with(status_code: int, body: dict) -> BotError:
        async def fake_post(**kwargs):
            return httpx.Response(status_code, json=body)

        monkeypatch.setattr(plane_bot_client, "_post", fake_post)
        with pytest.raises(BotError) as failure:
            await plane_bot_client.authorize_run(
                object(),
                user=SimpleNamespace(uid="u1"),
                workspace_id="workspace-1",
                instance_id="instance-1",
                bot_slug="plane-topic-patrol",
                kind="dispatch",
                request_id="request-1",
            )
        return failure.value

    in_flight = await authorize_with(409, {"code": "grant_in_flight", "message": "grant_in_flight"})
    assert in_flight.code == "bot_grant_in_flight"
    assert in_flight.status_code == 409
    assert in_flight.details == {}

    conflict = await authorize_with(409, {"code": "bot_request_conflict", "message": "bot_request_conflict"})
    assert conflict.code == "bot_request_conflict"
    assert conflict.status_code == 409
    assert conflict.details == {}

    unknown = await authorize_with(409, {"message": "conflict"})
    assert unknown.code == "bot_run_busy"
    assert unknown.status_code == 429
    assert unknown.message == "Plane 返回未知冲突，本次未运行"

    denied = await authorize_with(403, {"code": "plane_authorize_denied", "reason": "not_member"})
    assert denied.code == "plane_authorize_denied"
    assert denied.details == {"reason": "not_member"}


@pytest.mark.asyncio
async def test_plane_authorize_ask_maps_removed_membership_to_denied(monkeypatch):
    """成员资格被移除时按协议返回 denied，而不是伪装成 Plane 不可用。"""
    monkeypatch.setattr(plane_bot_client, "resolve_plane_user_id", lambda *args, **kwargs: _async_value("plane-user-1"))
    monkeypatch.setattr(plane_bot_client, "_base_url", lambda workspace_id: "http://plane.test")

    async def fake_post(**kwargs):
        return httpx.Response(403, json={"code": "plane_authorize_denied", "reason": "not_member"})

    monkeypatch.setattr(plane_bot_client, "_post", fake_post)
    monkeypatch.setattr(plane_bot_client, "cache_get", lambda *args, **kwargs: None)
    monkeypatch.setattr(plane_bot_client, "cache_set", lambda *args, **kwargs: None)
    result = await plane_bot_client.authorize_ask(
        object(),
        user=SimpleNamespace(uid="u1"),
        workspace_id="workspace-1",
        instance_ids=["instance-1"],
    )
    assert result == {
        "allowed": [],
        "denied": [{"instance_id": "instance-1", "reason": "not_member"}],
    }


async def _async_value(value):
    return value


def test_decision_expiry():
    now = utc_now_naive()
    fresh = _item(
        status="NEEDS_YOU",
        decision={"kind": "question", "expires_at": (now + timedelta(hours=1)).isoformat() + "Z"},
    )
    stale = _item(
        status="NEEDS_YOU",
        decision={"kind": "question", "expires_at": (now - timedelta(hours=1)).isoformat() + "Z"},
    )

    assert bot_service.decision_expired(fresh) is False
    assert bot_service.decision_expired(stale) is True
    assert bot_service.decision_expired(_item()) is False


def test_scope_key_is_deterministic_per_roster():
    first = bot_service._scope_key(
        visibility="team", owner_uid="u1", team={"department_ids": [2, 1], "user_uids": ["b", "a"]}
    )
    second = bot_service._scope_key(
        visibility="team", owner_uid="u2", team={"department_ids": [1, 2], "user_uids": ["a", "b"]}
    )

    assert first == second
    assert bot_service._scope_key(visibility="personal", owner_uid="u1", team=None) == "user:u1"
    assert bot_service._scope_key(visibility="workspace", owner_uid="u1", team=None) == "workspace"


def test_build_decision_combines_parallel_approval_requests():
    decision = bot_run_service.build_decision_from_interrupt(
        {
            "status": "human_approval_required",
            "approval": {
                "action_requests": [
                    {"name": "execute", "args": {"command": "cat result-a.json"}},
                    {"name": "execute", "args": {"command": "cat result-b.json"}},
                ]
            },
        },
        run_id="run-1",
        required_actor_uid="u1",
    )

    assert decision is not None
    assert decision["kind"] == "approval"
    assert decision["required_actor_uid"] == "u1"
    assert decision["action_request_count"] == 2
    assert decision["tool"]["name"] == "execute ×2"
    assert "result-a.json" in decision["tool"]["args_preview"]
    assert "result-b.json" in decision["tool"]["args_preview"]


def test_strip_optional_body_only_drops_report_next_to_findings():
    """非人工派发运行剥离 findings 附带的正文；人工派发与 report 分支原样保留。"""
    envelope = {
        "schema": "plane-agent-result.v1",
        "task": "research.topic_patrol",
        "run_id": "bot:1",
        "summary": "巡检完成",
        "findings": [{"title": "阶段停滞", "evidence_refs": ["stage:2"], "confidence": 0.8}],
        "report": {"markdown": "## 结论\n正文"},
    }

    for source in ("SCHEDULE", "EVENT", "LOOK_AROUND", "MEMORY_UPKEEP"):
        trimmed = bot_run_service.strip_optional_body(envelope, source=source)
        assert "report" not in trimmed
        assert trimmed["findings"] == envelope["findings"]
        assert trimmed["summary"] == "巡检完成"
        assert "report" in envelope

    assert bot_run_service.strip_optional_body(envelope, source="DISPATCH") is envelope

    report_only = {key: value for key, value in envelope.items() if key != "findings"}
    assert bot_run_service.strip_optional_body(report_only, source="SCHEDULE") is report_only
    assert bot_run_service.strip_optional_body(None, source="SCHEDULE") is None
