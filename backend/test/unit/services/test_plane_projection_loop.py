from __future__ import annotations

import asyncio
import importlib
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest

loop_mod = importlib.import_module("yuxi.services.plane_projection_loop")


@pytest.mark.asyncio
async def test_loop_logs_automation_metrics_on_interval(monkeypatch):
    """指标按周期输出：活跃队列与近 24 小时终态分布进入结构化日志。"""
    batches = iter([[("pending", 2), ("running", 1)], [("completed", 5), ("interrupted", 1)]])

    class FakeSession:
        async def execute(self, _query):
            return SimpleNamespace(all=lambda: next(batches))

    @asynccontextmanager
    async def fake_session_context():
        yield FakeSession()

    monkeypatch.setattr(loop_mod, "pg_manager", SimpleNamespace(get_async_session_context=fake_session_context))
    captured = []
    sink_id = loop_mod.logger.add(lambda message: captured.append(str(message)), level="INFO")
    try:
        await loop_mod._log_automation_metrics_once()
    finally:
        loop_mod.logger.remove(sink_id)
    assert any(
        "plane.automation.metrics pending=2 running=1 cancel_requested=0 completed_24h=5 failed_24h=0"
        " cancelled_24h=0 interrupted_24h=1" in line
        for line in captured
    )


@pytest.mark.asyncio
async def test_loop_tolerates_iteration_failures(monkeypatch):
    calls = {"n": 0}

    async def fake_project():
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("boom")
        if calls["n"] >= 3:
            raise asyncio.CancelledError

    monkeypatch.setattr(loop_mod, "_project_once", fake_project)
    monkeypatch.setattr(loop_mod, "POLL_SECONDS", 0.01)
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(loop_mod.plane_projection_loop(), timeout=5)
    assert calls["n"] == 3


@pytest.mark.asyncio
async def test_start_stop_is_idempotent():
    app = SimpleNamespace(state=SimpleNamespace(plane_projection_task=None))
    monkeypatch_target = loop_mod.POLL_SECONDS
    loop_mod.POLL_SECONDS = 0.01
    try:
        await loop_mod.start_plane_projection_loop(app)
        first = app.state.plane_projection_task
        await loop_mod.start_plane_projection_loop(app)
        assert app.state.plane_projection_task is first
        await loop_mod.stop_plane_projection_loop(app)
        assert app.state.plane_projection_task is None
        await loop_mod.stop_plane_projection_loop(app)
    finally:
        loop_mod.POLL_SECONDS = monkeypatch_target
