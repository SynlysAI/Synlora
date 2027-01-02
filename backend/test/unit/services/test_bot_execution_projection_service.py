"""待启动队列与 Worker/Run 技术投影的稳定原因和脱敏边界。"""

from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace

import pytest
from yuxi.services import bot_execution_projection_service as execution_service
from yuxi.services import bot_service
from yuxi.utils.datetime_utils import utc_now_naive

pytestmark = pytest.mark.unit


def _queue_item() -> SimpleNamespace:
    return SimpleNamespace(
        id="item-1",
        source="DISPATCH",
        requester={"kind": "user", "uid": "private-user-id", "label": "林研究员"},
        created_at=datetime(2027, 1, 2, 10, 0, 0),
    )


def _call(**changes) -> SimpleNamespace:
    values = {
        "id": "runstart:item-1",
        "payload": {"intent": "SECRET-PROMPT", "envelope": {"secret": "token"}},
        "attempts": 3,
        "created_at": datetime(2027, 1, 2, 10, 0, 0),
        "updated_at": datetime(2027, 1, 2, 10, 1, 0),
        "next_attempt_at": datetime(2027, 1, 2, 10, 2, 0),
        "last_error": "bot_run_busy",
    }
    values.update(changes)
    return SimpleNamespace(**values)


def test_queue_projection_has_stable_reason_and_drops_payload_intent():
    """队列只投影服务端等待原因和重试事实，不返回外呼载荷、意图或内部用户 ID。"""
    view = execution_service._queue_view(_queue_item(), _call())

    assert view["item_id"] == "item-1"
    assert view["trigger"] == {"code": "dispatch", "label": "用户派发"}
    assert view["requester"] == {"kind": "user", "label": "林研究员"}
    assert view["attempts"] == 3
    assert view["state"] == "waiting"
    assert view["reason_code"] == "waiting_capacity"
    assert view["reason"] == "等待执行容量，系统会自动继续"
    assert "payload" not in view
    assert "SECRET-PROMPT" not in str(view)
    assert "private-user-id" not in str(view)


def test_queue_projection_does_not_echo_arbitrary_last_error_path():
    """未知或疑似宿主路径的 last_error 只显示通用重试原因，不冒充容量等待。"""
    view = execution_service._queue_view(
        _queue_item(),
        _call(last_error="/home/private/workspace/secret.txt"),
    )

    assert view["last_error_code"] == ""
    assert view["reason_code"] == "waiting_retry"
    assert view["reason"] == "运行启动暂时未完成，系统会自动重试"
    assert "/home/private" not in str(view)

    first_attempt = execution_service._queue_view(_queue_item(), _call(last_error=""))
    assert first_attempt["reason_code"] == "waiting_capacity"

    unknown = execution_service._queue_view(_queue_item(), _call(last_error="TimeoutError"))
    assert unknown["reason_code"] == "waiting_retry"
    assert unknown["last_error_code"] == "TimeoutError"


def test_attempt_projection_omits_error_message_and_attempt_token():
    """Worker attempt 只给稳定身份前缀、时间和分类，不返回原始错误正文。"""
    attempt = SimpleNamespace(
        attempt_no=2,
        worker_id="worker-abc:private-attempt-token",
        started_at=datetime(2027, 1, 2, 10, 0, 0),
        heartbeat_at=datetime(2027, 1, 2, 10, 0, 30),
        lease_expires_at=datetime(2027, 1, 2, 10, 2, 0),
        finished_at=datetime(2027, 1, 2, 10, 1, 0),
        outcome="lease_expired",
        error_type="worker_lease_expired",
        error_message="/home/private/workspace/secret.txt SECRET-PROMPT",
    )

    view = execution_service._attempt_view(attempt)

    assert view["worker"] == "worker-abc"
    assert view["outcome"] == "lease_expired"
    assert view["outcome_label"] == "租约已过期"
    assert view["error_code"] == "worker_lease_expired"
    assert "private-attempt-token" not in str(view)
    assert "SECRET-PROMPT" not in str(view)
    assert "/home/private" not in str(view)


def test_attempt_projection_hides_host_like_worker_identity():
    """异常 Worker owner 不把路径样式字符串带入技术详情。"""
    attempt = SimpleNamespace(
        attempt_no=1,
        worker_id="/home/private/worker:token",
        started_at=utc_now_naive(),
        heartbeat_at=None,
        lease_expires_at=None,
        finished_at=None,
        outcome=None,
        error_type=None,
        error_message="",
    )

    assert execution_service._attempt_view(attempt)["worker"] == "worker"


@pytest.mark.asyncio
async def test_queue_and_detail_apply_hard_limits(monkeypatch):
    """队列与 attempt 查询都受固定上限约束，截断事实显式返回。"""
    captured = {}

    async def fake_get_instance(*_args, **_kwargs):
        return SimpleNamespace(id="instance-1")

    class FakeBotRepository:
        def __init__(self, _db):
            pass

        async def list_queued_start_items(self, instance_id, *, limit):
            captured["queue_limit"] = limit
            assert instance_id == "instance-1"
            return []

    monkeypatch.setattr(bot_service, "get_instance", fake_get_instance)
    monkeypatch.setattr(execution_service, "BotRepository", FakeBotRepository)
    payload = await execution_service.list_execution_queue(
        SimpleNamespace(),
        user=SimpleNamespace(),
        instance_id="instance-1",
        limit=500,
    )
    assert payload["items"] == []
    assert captured["queue_limit"] == 100

    item = SimpleNamespace(id="item-1", run_id="run-1")

    async def fake_get_item(*_args, **_kwargs):
        return item

    attempts = [
        SimpleNamespace(
            attempt_no=index + 1,
            worker_id=f"worker-{index}:token",
            started_at=utc_now_naive(),
            heartbeat_at=None,
            lease_expires_at=None,
            finished_at=None,
            outcome=None,
            error_type=None,
            error_message="",
        )
        for index in range(101)
    ]
    run = SimpleNamespace(
        id="run-1",
        status="running",
        created_at=utc_now_naive(),
        started_at=utc_now_naive(),
        prepared_at=None,
        first_model_request_at=None,
        first_output_at=None,
        finished_at=None,
        error_type=None,
        error_message="SECRET-PROMPT",
    )

    class FakeAgentRunRepository:
        def __init__(self, _db):
            pass

        async def get_run(self, run_id):
            assert run_id == "run-1"
            return run

        async def list_recent_run_attempts(self, run_id, *, limit):
            assert run_id == "run-1"
            assert limit == 100
            return attempts[-limit:], True

    monkeypatch.setattr(bot_service, "get_item_for_user", fake_get_item)
    monkeypatch.setattr(execution_service, "AgentRunRepository", FakeAgentRunRepository)
    detail = await execution_service.get_execution_detail(
        SimpleNamespace(),
        user=SimpleNamespace(),
        item_id="item-1",
    )
    assert len(detail["attempts"]) == 100
    assert detail["attempts"][0]["attempt_no"] == 2
    assert detail["attempts"][-1]["attempt_no"] == 101
    assert detail["attempts_truncated"] is True
    assert "SECRET-PROMPT" not in str(detail)
