from __future__ import annotations

import importlib
import json
import time
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest

router = importlib.import_module("server.routers.plane_compat_router")
run_queue = importlib.import_module("yuxi.services.run_queue_service")
service_mod = importlib.import_module("yuxi.services.plane_session_compat_service")

USER = SimpleNamespace(id=7, uid="plane:p1", username="alice", role="user")


class _EndOfStream(Exception):
    """假时钟走完预定轮数后终止事件流。"""


class _Clock:
    """假时间：sleep 直接推进单调时钟，不产生真实等待。"""

    def __init__(self, ticks: int):
        self.now = 100.0
        self.sleeps: list[float] = []
        self._ticks = ticks

    def monotonic(self) -> float:
        return self.now

    async def sleep(self, delay: float) -> None:
        self.sleeps.append(delay)
        self.now += delay
        if len(self.sleeps) >= self._ticks:
            raise _EndOfStream


def _delta_entry(text: str, seq: str = "1-0") -> dict:
    """worker 写入 run 事件流的单条增量信标。"""
    chunk = json.dumps({"status": "loading", "stream_event": {"type": "message_delta", "content": text}})
    return {"seq": seq, "event_type": "messages", "payload": {"payload": {"items": [chunk]}}, "ts": 1}


def _durable(event_type: str, seq: int) -> dict:
    return {"seq": seq, "type": event_type, "payload": {"run_id": "v1-run"}, "ts": "2026-11-30T00:00:00+00:00"}


class _Polls:
    """按调用顺序交出预置结果（用完后返回默认值），并记录真实被调用的次数。"""

    def __init__(self, scripted: list[list[dict]]):
        self.scripted = list(scripted)
        self.calls = 0

    def next(self) -> list[dict]:
        self.calls += 1
        return self.scripted.pop(0) if self.scripted else []


async def _run_stream(
    monkeypatch, *, clock: _Clock, durable_polls: list[list[dict]], live_polls: list[list[dict]], stream_context
):
    """按给定的 PG/Redis 返回序列驱动 v1 事件流，返回 (帧, PostgreSQL 轮询次数, Redis 轮询次数)。"""
    durable = _Polls(durable_polls)
    live = _Polls(live_polls)

    async def no_own_session(self, _thread_id, _user):
        return None

    async def events_after(self, _thread_id, _user, _cursor):
        return durable.next()

    async def current_stream_context(self, _thread_id):
        return stream_context

    @asynccontextmanager
    async def session_context():
        yield object()

    monkeypatch.setattr(service_mod.PlaneSessionCompatService, "get_own_session", no_own_session)
    monkeypatch.setattr(service_mod.PlaneSessionCompatService, "events_after", events_after)
    monkeypatch.setattr(service_mod.PlaneSessionCompatService, "current_stream_context", current_stream_context)
    monkeypatch.setattr(
        "yuxi.storage.postgres.manager.pg_manager", SimpleNamespace(get_async_session_context=session_context)
    )
    monkeypatch.setattr(run_queue, "get_last_run_stream_seq", lambda _run_id: _async("10-0"))
    monkeypatch.setattr(run_queue, "list_run_stream_events", lambda *_a, **_k: _async(live.next()))
    monkeypatch.setattr(
        router, "time", SimpleNamespace(monotonic=clock.monotonic, strftime=time.strftime, gmtime=time.gmtime)
    )
    monkeypatch.setattr(router, "asyncio", SimpleNamespace(sleep=clock.sleep))

    request = SimpleNamespace(headers={}, is_disconnected=lambda: _async(False))
    response = await router.plane_stream_events("t1", request, -1, USER, None)
    frames: list[str] = []
    with pytest.raises(_EndOfStream):
        async for frame in response.body_iterator:
            frames.append(frame)
    return frames, durable.calls, live.calls


class _AsyncValue:
    def __init__(self, value):
        self._value = value

    def __await__(self):
        if False:
            yield
        return self._value


def _async(value):
    return _AsyncValue(value)


def _frame_types(frames: list[str]) -> list[tuple[str, str]]:
    """把 SSE 帧折叠成 (event 名, data 里的文本) 便于断言顺序。"""
    parsed = []
    for frame in frames:
        lines = frame.splitlines()
        event = next(line[len("event: ") :] for line in lines if line.startswith("event: "))
        data = next(line[len("data: ") :] for line in lines if line.startswith("data: "))
        parsed.append((event, str(json.loads(data).get("payload", {}).get("text", ""))))
    return parsed


@pytest.mark.asyncio
async def test_stream_polls_live_deltas_from_redis_between_postgres_polls(monkeypatch):
    """增量按 Redis 快轮询转发，PostgreSQL 只按原节奏轮询；有增量保持最快节奏，空闲时退避。"""
    clock = _Clock(ticks=6)
    durable_polls = [[_durable("turn/start", 0), _durable("user/message", 1)]]
    live_polls = [[], [_delta_entry("你好")], [], [_delta_entry("，世界", "2-0")], [], []]

    frames, postgres_polls, redis_polls = await _run_stream(
        monkeypatch,
        clock=clock,
        durable_polls=durable_polls,
        live_polls=live_polls,
        stream_context=("v1-run", "run-internal"),
    )

    assert _frame_types(frames) == [
        ("turn/start", ""),
        ("user/message", ""),
        ("llm/delta", "你好"),
        ("llm/delta", "，世界"),
    ]
    # 0.00 PG+Redis 空 → 0.10 Redis 命中 → 0.15 Redis 空 → 0.25 PG+Redis 命中 → 0.30 空 → 0.40 空
    assert clock.sleeps == [0.1, 0.05, 0.1, 0.05, 0.1, 0.2]
    assert redis_polls == 6  # 每一轮都读了 Redis 事件流
    assert postgres_polls == 2  # PostgreSQL 只在 0.00 与 0.25 被轮询，不随增量轮询增加


@pytest.mark.asyncio
async def test_stream_skips_live_polling_while_thread_has_no_run(monkeypatch):
    """会话没有 run 时不读 Redis 事件流，保持原来的低频轮询。"""
    clock = _Clock(ticks=3)
    live_polls = [[_delta_entry("不应出现")]] * 3

    frames, _, redis_polls = await _run_stream(
        monkeypatch,
        clock=clock,
        durable_polls=[[_durable("turn/end", 0)]],
        live_polls=live_polls,
        stream_context=("", None),
    )

    assert _frame_types(frames) == [("turn/end", "")]
    assert clock.sleeps == [1.0, 1.0, 1.0]
    assert redis_polls == 0  # 没有读 Redis 事件流
