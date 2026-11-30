"""Run 事件流增量块的写出节奏：模型输出按到达逐批写出，不攒成大段。"""

from __future__ import annotations

import asyncio
import importlib

import pytest

run_worker = importlib.import_module("yuxi.services.run_worker")

# 相邻增量块的间隔；上一批必须在这之内写出
CHUNK_GAP_SECONDS = 0.05


def _delta(text: str) -> dict:
    return {
        "status": "loading",
        "response": text,
        "thread_id": "t1",
        "stream_event": {"type": "message_delta", "content": text},
    }


@pytest.mark.asyncio
async def test_loading_chunks_are_flushed_at_streaming_cadence(monkeypatch: pytest.MonkeyPatch):
    """模型每 50ms 吐一个增量时，每个增量随下一个增量到达即写出，不累积到 100ms 以上。"""
    batches: list[list[str]] = []

    async def fake_append_run_event(run_id: str, event_type: str, payload: dict, *, thread_id: str | None = None):
        batches.append([chunk["response"] for chunk in payload["items"]])

    monkeypatch.setattr(run_worker, "append_run_event", fake_append_run_event)

    # 与 process_agent_run 的构造方式一致：间隔由模块常量显式传入
    writer = run_worker.ChunkedEventWriter(
        "run-1", "t1", interval_ms=run_worker.LOADING_FLUSH_INTERVAL_MS, max_chars=run_worker.LOADING_FLUSH_MAX_CHARS
    )
    for index in range(5):
        await asyncio.sleep(CHUNK_GAP_SECONDS)
        await writer.append(_delta(f"c{index}"))

    # 首个增量开启计时，与第二个增量同批；此后每个增量都单独写出
    assert batches == [["c0", "c1"], ["c2"], ["c3"], ["c4"]]
