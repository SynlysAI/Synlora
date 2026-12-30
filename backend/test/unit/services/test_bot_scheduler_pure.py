"""常驻 Bot 调度器的纯逻辑：回滚后重新加载匹配对象时的容错。"""

from __future__ import annotations

import pytest
from sqlalchemy.exc import InvalidRequestError, MissingGreenlet
from yuxi.services import bot_scheduler


class _FakeDB:
    """只记录 refresh 调用的最小会话替身。"""

    def __init__(self, error: Exception | None = None):
        self.error = error
        self.refreshed: list[object] = []

    async def refresh(self, obj) -> None:
        self.refreshed.append(obj)
        if self.error is not None:
            raise self.error


@pytest.mark.asyncio
async def test_refresh_if_present_reloads_object():
    """回滚后正常重新加载未处理的对象。"""
    db = _FakeDB()
    obj = object()

    reloaded = await bot_scheduler._refresh_if_present(db, obj)

    assert reloaded is True
    assert db.refreshed == [obj]


@pytest.mark.asyncio
async def test_refresh_if_present_reports_vanished_row():
    """行已被并发删除时返回 False，让调用方跳过而不是中断整批触发。"""
    db = _FakeDB(InvalidRequestError("Could not refresh instance; the row was not found"))

    reloaded = await bot_scheduler._refresh_if_present(db, object())

    assert reloaded is False
    assert len(db.refreshed) == 1


@pytest.mark.asyncio
async def test_refresh_if_present_propagates_missing_greenlet():
    """过期加载在异步上下文失败时必须原样抛出，不能误记成「行已消失」。"""
    db = _FakeDB(MissingGreenlet("greenlet_spawn has not been called"))

    with pytest.raises(MissingGreenlet):
        await bot_scheduler._refresh_if_present(db, object())
