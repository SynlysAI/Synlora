from __future__ import annotations

import importlib
import uuid

import pytest

from yuxi.services.bot_errors import BotError

router = importlib.import_module("server.routers.bot_compat_router")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "call",
    [
        lambda: router.get_memory_revision("instance-1", 1, user=None, db=object()),
        lambda: router.put_memory("instance-1", {"content": "x"}, user=None, db=object()),
        lambda: router.review_memory("instance-1", {"revision": 1}, user=None, db=object()),
        lambda: router.accept_item("item-1", {}, user=None, db=object()),
    ],
)
async def test_m3_compat_endpoints_return_disabled_when_bots_are_off(monkeypatch, call):
    """M3 新增的兼容端点与原生端点一致，总开关关闭时先返回 bot_disabled。"""

    def disabled():
        raise BotError("bot_disabled", "当前部署未启用常驻 Bot")

    monkeypatch.setattr(router.bot_service, "require_enabled", disabled)

    with pytest.raises(BotError) as failure:
        await call()
    assert failure.value.code == "bot_disabled"


def _trigger_payload(**changes):
    payload = {
        "trigger_id": "trigger-1",
        "plane_workspace_id": str(uuid.uuid4()),
        "event_key": "work_item.status_changed",
        "target": {"type": "issue", "id": "issue-1"},
        "occurred_at": "2026-12-26T00:00:00Z",
        "payload": {"status": "Done"},
        "dedup_key": "work_item.status_changed:issue:issue-1",
    }
    payload.update(changes)
    return payload


def test_trigger_validation_enforces_contract_lengths():
    """触发体长度契约在入口校验，避免超长去重键落到 String(190) 列报错。"""
    normalized = router._validate_trigger(_trigger_payload())
    assert normalized["dedup_key"] == "work_item.status_changed:issue:issue-1"

    fallback = router._validate_trigger(_trigger_payload(dedup_key=None))
    assert fallback["dedup_key"] == "trigger-1"

    for field, limit in (("trigger_id", 128), ("dedup_key", 190)):
        with pytest.raises(BotError) as failure:
            router._validate_trigger(_trigger_payload(**{field: "x" * (limit + 1)}))
        assert failure.value.code == "bot_invalid_request"
    with pytest.raises(BotError) as failure:
        router._validate_trigger(_trigger_payload(target={"type": "issue", "id": "x" * 65}))
    assert failure.value.code == "bot_invalid_request"
