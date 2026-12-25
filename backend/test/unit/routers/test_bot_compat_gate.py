from __future__ import annotations

import importlib

import pytest

from yuxi.services.bot_errors import BotError

router = importlib.import_module("server.routers.bot_compat_router")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "call",
    [
        lambda: router.get_memory_revision("instance-1", 1, user=None, db=object()),
        lambda: router.put_memory("instance-1", {"content": "x"}, user=None, db=object()),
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
