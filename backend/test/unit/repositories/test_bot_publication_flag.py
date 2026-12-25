"""常驻 Bot 总开关：关闭时不下发 bot，v1 清单保持旧行为。"""

from __future__ import annotations

import pytest
from yuxi.repositories import agent_repository
from yuxi.services import bot_service
from yuxi.services.bot_errors import BotError
from yuxi.storage.postgres.models_business import Agent

pytestmark = pytest.mark.unit


def _preset_row() -> Agent:
    return Agent(
        slug="plane-topic-patrol",
        backend_id="ChatbotAgent",
        is_subagent=False,
        created_by=None,
        config_json={"context": {}},
    )


def test_disabled_flag_hides_bot_and_keeps_v1_manifest(monkeypatch):
    agent = _preset_row()
    monkeypatch.setenv("SYNLORA_BOTS_ENABLED", "0")

    assert agent_repository.declared_bot(agent) is None
    assert agent_repository.published_bot(agent) == (None, None)
    published = agent_repository._public_manifest(agent).model_dump(
        mode="json", by_alias=True, exclude_none=True
    )
    assert published["surfaces"] == ["chat", "schedule"]
    assert published["task"]["roles"] == ["research.topic_patrol"]

    with pytest.raises(BotError) as excinfo:
        bot_service.require_enabled()
    assert excinfo.value.code == "bot_disabled"
    assert excinfo.value.status_code == 404


def test_enabled_flag_publishes_bot(monkeypatch):
    monkeypatch.setenv("SYNLORA_BOTS_ENABLED", "1")
    published, state = agent_repository.published_bot(_preset_row())

    assert state == "approved"
    assert published["surfaces"] == ["dispatch", "automation"]
